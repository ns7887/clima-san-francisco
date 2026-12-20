"""
Pronóstico para San Francisco (Córdoba): promedio de varios modelos.

Qué hace:
  1. Le pide a Open-Meteo el pronóstico de 8 días (hoy + los 7 siguientes),
     diario y por hora, de 6 modelos: temperatura, sensación térmica, lluvia,
     viento, nubosidad, humedad e índice UV.
  2. Guarda TODOS los modelos en "historial_pronosticos.csv" (diario) y
     "historial_horario.csv" (por hora, primeros 3 días), para medir más
     adelante cuál acierta más en la ciudad.
  3. Calcula el promedio de los modelos elegidos en USAR_EN_PROMEDIO.
  4. Calcula la hora exacta de amanecer y atardecer para la ciudad.
  5. Crea "index.html": la página con un menú lateral (Hoy, Semana,
     Amplitud térmica, Amanecer/atardecer), recomendaciones rápidas, índice UV,
     viento, humedad, intensidad de la lluvia y un fondo que cambia según la
     hora del día y el clima.

Datos: Open-Meteo.com (licencia CC BY 4.0). Uso gratuito no comercial.
No necesita instalar nada extra, solo Python.
"""

import calendar
import csv
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from statistics import mean
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

# Para que los acentos se vean bien en la consola de Windows
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# Coordenadas de San Francisco, Córdoba (estación UTN)
LATITUD = -31.4369
LONGITUD = -61.8711

# Cuántos días se piden: hoy + los 7 siguientes
DIAS_PRONOSTICO = 8

# Nombre para mostrar -> nombre que usa Open-Meteo
MODELOS = {
    "ECMWF (europeo)": "ecmwf_ifs025",
    "GFS (NOAA, EE.UU.)": "gfs_seamless",
    "ICON (Alemania)": "icon_seamless",
    "GEM (Canadá)": "gem_seamless",
    "Météo-France": "meteofrance_seamless",
    "JMA (Japón)": "jma_seamless",
}

# Los modelos que entran en el promedio de la página.
# Todos se siguen descargando y guardando en los CSV, pero solo estos
# se promedian. Para cambiar la selección, agregá o quitá nombres de
# esta lista (tienen que estar escritos igual que en MODELOS).
# Más adelante, cuando midamos qué modelo acierta más en San Francisco,
# esta elección se va a reemplazar por pesos calculados con datos reales.
USAR_EN_PROMEDIO = [
    "ECMWF (europeo)",
    "GFS (NOAA, EE.UU.)",
    "ICON (Alemania)",
    "GEM (Canadá)",
    "Météo-France",
]

# El índice UV solo lo publica el modelo GFS: los demás servicios
# meteorológicos no lo incluyen en sus datos abiertos.
MODELOS_CON_UV = {"gfs_seamless"}

# Créditos a las instituciones que generan cada modelo
CREDITOS = {
    "ECMWF (europeo)": "ECMWF (Centro Europeo de Pronósticos a Plazo Medio)",
    "GFS (NOAA, EE.UU.)": "NOAA (EE.UU.)",
    "ICON (Alemania)": "DWD (Servicio Meteorológico de Alemania)",
    "GEM (Canadá)": "Environment and Climate Change Canada",
    "Météo-France": "Météo-France",
    "JMA (Japón)": "JMA (Agencia Meteorológica de Japón)",
}

# Umbrales para avisar que los modelos discrepan (resumen diario)
DISCREPANCIA_TEMP_C = 5      # diferencia entre el modelo más cálido y el más frío
DISCREPANCIA_LLUVIA_MM = 15  # diferencia entre el que más y el que menos llueve
UMBRAL_LLUVIA_DIA_MM = 1.0   # desde cuántos mm en el día se considera que "pronostica lluvia"
UMBRAL_LLUVIA_HORA_MM = 0.1  # desde cuántos mm en una hora se considera que "pronostica lluvia"

# Hora de Argentina (UTC-3 todo el año, no hay horario de verano).
# Sirve para que la fecha y la hora sean las de Argentina aunque el programa
# corra en un servidor de otro país.
UTC_ARG = -3
ZONA_ARG = timezone(timedelta(hours=UTC_ARG))

CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_CSV = os.path.join(CARPETA, "historial_pronosticos.csv")
ARCHIVO_CSV_HORARIO = os.path.join(CARPETA, "historial_horario.csv")
ARCHIVO_HTML = os.path.join(CARPETA, "index.html")

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

# Categorías (las mismas se usan en el JavaScript de la página).
# UV: escala de la Organización Mundial de la Salud.
UV_CATEGORIAS = ["Bajo", "Moderado", "Alto", "Muy alto", "Extremo"]
# Viento (velocidad a 10 m): umbrales de la escala de Beaufort, en km/h.
VIENTO_CATEGORIAS = ["Calmo", "Brisa suave", "Brisa fresca", "Viento fuerte", "Viento muy fuerte"]


def categoria_uv(uv):
    """0 = Bajo (0-2), 1 = Moderado (3-5), 2 = Alto (6-7), 3 = Muy alto (8-10), 4 = Extremo (11+)."""
    u = int(round(uv))
    return 0 if u < 3 else 1 if u < 6 else 2 if u < 8 else 3 if u < 11 else 4


def categoria_viento(kmh):
    """0 = Calmo (<12), 1 = Brisa suave (12-28), 2 = Brisa fresca (29-38), 3 = Fuerte (39-61), 4 = Muy fuerte (62+)."""
    v = int(round(kmh))
    return 0 if v < 12 else 1 if v < 29 else 2 if v < 39 else 3 if v < 62 else 4


# ----------------------------------------------------------------------------
# Descarga de datos
# ----------------------------------------------------------------------------

# Si Open-Meteo rechaza algún dato para un modelo (error 400), se vuelve a
# pedir sacando datos opcionales, de más a menos, hasta que lo acepte.
NIVELES = [
    {"sensacion": True, "viento": True, "nubes": True, "uv": True},
    {"sensacion": True, "viento": True, "nubes": True, "uv": False},
    {"sensacion": True, "viento": False, "nubes": False, "uv": False},
    {"sensacion": False, "viento": False, "nubes": False, "uv": False},
]


def pedir_pronostico(codigo_modelo, nivel=0):
    """Pide a Open-Meteo el pronóstico diario y por hora de un modelo."""
    n = NIVELES[nivel]
    diario = ["temperature_2m_max", "temperature_2m_min", "precipitation_sum"]
    por_hora = ["temperature_2m", "precipitation"]
    if n["sensacion"]:
        diario += ["apparent_temperature_max", "apparent_temperature_min"]
        por_hora += ["apparent_temperature"]
    if n["viento"]:
        diario += ["wind_speed_10m_max", "wind_gusts_10m_max"]
        por_hora += ["wind_speed_10m", "wind_gusts_10m", "wind_direction_10m"]
    if n["nubes"]:
        por_hora += ["cloud_cover", "relative_humidity_2m"]
    if n["uv"] and codigo_modelo in MODELOS_CON_UV:
        diario += ["uv_index_max"]
        por_hora += ["uv_index"]
    parametros = {
        "latitude": LATITUD,
        "longitude": LONGITUD,
        "daily": ",".join(diario),
        "hourly": ",".join(por_hora),
        "timezone": "America/Argentina/Cordoba",
        "forecast_days": DIAS_PRONOSTICO,
        "models": codigo_modelo,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode(parametros)
    with urlopen(url, timeout=30) as respuesta:
        return json.load(respuesta)


def pedir_con_respaldo(codigo_modelo):
    """Prueba pedir todo y, si un modelo rechaza algo, vuelve a pedir con menos datos."""
    ultimo_error = None
    for nivel in range(len(NIVELES)):
        try:
            return pedir_pronostico(codigo_modelo, nivel)
        except HTTPError as e:
            if e.code != 400:
                raise
            ultimo_error = e
    raise ultimo_error


def descargar_todo():
    """Descarga todos los modelos. Devuelve (diarios, horarios), cada uno {nombre: datos}."""
    diarios, horarios = {}, {}
    for nombre, codigo in MODELOS.items():
        try:
            datos = pedir_con_respaldo(codigo)
            diarios[nombre] = datos["daily"]
            if "hourly" in datos:
                horarios[nombre] = datos["hourly"]
            print(f"  OK     {nombre}")
        except HTTPError as e:
            print(f"  ERROR  {nombre}: el servidor respondió {e.code}")
        except URLError as e:
            print(f"  ERROR  {nombre}: no hay conexión ({e.reason})")
        except Exception as e:
            print(f"  ERROR  {nombre}: {e}")
    return diarios, horarios


def guardar_csv(diarios, horarios, ahora):
    """Suma todas las filas a los historiales (se acumulan cada vez que se ejecuta)."""
    nuevo = not os.path.exists(ARCHIVO_CSV)
    with open(ARCHIVO_CSV, "a", newline="", encoding="utf-8") as f:
        escritor = csv.writer(f)
        if nuevo:
            escritor.writerow(["fecha_descarga", "modelo", "fecha_pronosticada",
                               "tmax", "tmin", "lluvia_mm"])
        for nombre, d in diarios.items():
            for j, fecha in enumerate(d["time"]):
                escritor.writerow([ahora, nombre, fecha,
                                   d["temperature_2m_max"][j],
                                   d["temperature_2m_min"][j],
                                   d["precipitation_sum"][j]])

    if not horarios:
        return
    nuevo = not os.path.exists(ARCHIVO_CSV_HORARIO)
    with open(ARCHIVO_CSV_HORARIO, "a", newline="", encoding="utf-8") as f:
        escritor = csv.writer(f)
        if nuevo:
            escritor.writerow(["fecha_descarga", "modelo", "hora_pronosticada",
                               "temp", "lluvia_mm"])
        for nombre, h in horarios.items():
            # Solo se guardan las primeras 72 horas (3 días) para que el archivo
            # no crezca demasiado. El historial diario sí guarda los 8 días.
            for j in range(min(72, len(h["time"]))):
                escritor.writerow([ahora, nombre, h["time"][j],
                                   h["temperature_2m"][j], h["precipitation"][j]])


# ----------------------------------------------------------------------------
# Promedios
# ----------------------------------------------------------------------------

def _lista(d, clave):
    """Devuelve d[clave]; si el modelo no la trajo, una lista de None."""
    return d.get(clave) or [None] * len(d["time"])


def promedio_o_none(valores):
    return mean(valores) if valores else None


def direccion_media(grados):
    """Promedio de direcciones del viento (en grados), teniendo en cuenta que 359° y 1° son casi iguales."""
    if not grados:
        return None
    s = sum(math.sin(math.radians(g)) for g in grados)
    c = sum(math.cos(math.radians(g)) for g in grados)
    if abs(s) < 1e-9 and abs(c) < 1e-9:
        return None
    return math.degrees(math.atan2(s, c)) % 360


# Nombre interno -> nombre del dato en Open-Meteo
CLAVES_DIARIAS = {
    "tmax": "temperature_2m_max", "tmin": "temperature_2m_min", "lluvia": "precipitation_sum",
    "smax": "apparent_temperature_max", "smin": "apparent_temperature_min",
    "uvmax": "uv_index_max", "vmax": "wind_speed_10m_max", "rmax": "wind_gusts_10m_max",
}
CLAVES_HORARIAS = {
    "t": "temperature_2m", "ll": "precipitation", "s": "apparent_temperature",
    "uv": "uv_index", "v": "wind_speed_10m", "r": "wind_gusts_10m",
    "d": "wind_direction_10m", "n": "cloud_cover", "hu": "relative_humidity_2m",
}


def valores_por_fecha(d):
    """Datos diarios de un modelo como {fecha: {tmax, tmin, lluvia, smax, ...}}."""
    columnas = {clave: _lista(d, nombre) for clave, nombre in CLAVES_DIARIAS.items()}
    return {fecha: {clave: columnas[clave][i] for clave in CLAVES_DIARIAS}
            for i, fecha in enumerate(d["time"])}


def calcular_promedios(diarios):
    """Promedio por día de los modelos elegidos (ignora los que no tienen dato)."""
    usados = [m for m in USAR_EN_PROMEDIO if m in diarios]
    por_modelo = {m: valores_por_fecha(diarios[m]) for m in usados}
    fechas = sorted({f for datos in por_modelo.values() for f in datos})

    dias = []
    for fecha in fechas:
        v = {clave: [] for clave in CLAVES_DIARIAS}
        for datos in por_modelo.values():
            for clave, valor in datos.get(fecha, {}).items():
                if valor is not None:
                    v[clave].append(valor)
        tmaxs, tmins, lluvias = v["tmax"], v["tmin"], v["lluvia"]
        if not tmaxs or not tmins:
            continue  # ningún modelo tiene datos para ese día

        con_lluvia = sum(1 for x in lluvias if x >= UMBRAL_LLUVIA_DIA_MM)
        dias.append({
            "fecha": fecha,
            "tmax": mean(tmaxs),
            "tmin": mean(tmins),
            "sens_max": promedio_o_none(v["smax"]),
            "sens_min": promedio_o_none(v["smin"]),
            "uv_max": promedio_o_none(v["uvmax"]),
            "viento_max": promedio_o_none(v["vmax"]),
            "rafaga_max": promedio_o_none(v["rmax"]),
            "tmax_rango": (min(tmaxs), max(tmaxs)),
            "lluvia": mean(lluvias) if lluvias else 0.0,
            "lluvia_rango": (min(lluvias), max(lluvias)) if lluvias else (0.0, 0.0),
            "modelos_con_lluvia": con_lluvia,
            "prob": round(100 * con_lluvia / len(lluvias)) if lluvias else 0,
            "modelos_total": len(tmaxs),
            "discrepan": bool(
                (max(tmaxs) - min(tmaxs) >= DISCREPANCIA_TEMP_C)
                or (lluvias and max(lluvias) - min(lluvias) >= DISCREPANCIA_LLUVIA_MM)
            ),
        })
    return dias, usados


def calcular_horas(horarios, usados, fecha_texto, cantidad=DIAS_PRONOSTICO * 24):
    """
    Promedio hora por hora durante 'cantidad' horas seguidas, empezando a las
    00:00 de 'fecha_texto' (formato 'AAAA-MM-DD').
    Probabilidad de lluvia = porcentaje de modelos que prevén lluvia esa hora.
    """
    por_modelo = {}
    for m in usados:
        h = horarios.get(m)
        if not h:
            continue
        columnas = {clave: _lista(h, nombre) for clave, nombre in CLAVES_HORARIAS.items()}
        por_modelo[m] = {
            hora: {clave: columnas[clave][i] for clave in CLAVES_HORARIAS}
            for i, hora in enumerate(h["time"])
        }

    inicio = datetime.strptime(fecha_texto, "%Y-%m-%d")
    horas = []
    for k in range(cantidad):
        momento = inicio + timedelta(hours=k)
        clave_hora = momento.strftime("%Y-%m-%dT%H:00")
        v = {clave: [] for clave in CLAVES_HORARIAS}
        for datos in por_modelo.values():
            for clave, valor in datos.get(clave_hora, {}).items():
                if valor is not None:
                    v[clave].append(valor)
        if not v["t"]:
            continue
        lluvias = v["ll"]
        con_lluvia = sum(1 for x in lluvias if x >= UMBRAL_LLUVIA_HORA_MM)
        # Intensidad: cuánto llueve según los modelos que SÍ prevén lluvia esa hora
        # (si se promediara con los que prevén 0, la intensidad quedaría subestimada)
        lluvia_prevista = [x for x in lluvias if x >= UMBRAL_LLUVIA_HORA_MM]
        horas.append({
            "fecha": momento.strftime("%Y-%m-%d"),
            "hora": momento.hour,
            "temp": mean(v["t"]),
            "sens": promedio_o_none(v["s"]),
            "lluvia_mm": mean(lluvias) if lluvias else 0.0,
            "prob": round(100 * con_lluvia / len(lluvias)) if lluvias else 0,
            "uv": promedio_o_none(v["uv"]),
            "viento": promedio_o_none(v["v"]),
            "rafaga": promedio_o_none(v["r"]),
            "dir": direccion_media(v["d"]),
            "nubes": promedio_o_none(v["n"]),
            "humedad": promedio_o_none(v["hu"]),
            "intensidad": mean(lluvia_prevista) if lluvia_prevista else 0.0,
        })
    return horas


def ventana_horas(horas, ahora_dt, cantidad=24):
    """Las 'cantidad' horas que empiezan en la hora que está transcurriendo."""
    actual = (ahora_dt.strftime("%Y-%m-%d"), ahora_dt.hour)
    return [h for h in horas if (h["fecha"], h["hora"]) >= actual][:cantidad]


def _redondeado(x, decimales=0):
    if x is None:
        return None
    return round(x, decimales) if decimales else int(round(x))


def horas_json(horas):
    """Todas las horas, en formato compacto, para que la página elija las 24 que corresponden."""
    filas = [{"f": h["fecha"], "h": h["hora"], "t": round(h["temp"], 1),
              "s": _redondeado(h["sens"], 1), "p": h["prob"], "mm": round(h["lluvia_mm"], 2),
              "u": _redondeado(h["uv"], 1), "v": _redondeado(h["viento"]),
              "r": _redondeado(h["rafaga"]), "d": _redondeado(h["dir"]),
              "n": _redondeado(h["nubes"]), "hu": _redondeado(h["humedad"]),
              "mi": round(h["intensidad"], 1)} for h in horas]
    return json.dumps(filas, ensure_ascii=False, separators=(",", ":"))


# ----------------------------------------------------------------------------
# Amanecer y atardecer (cálculo astronómico, algoritmo de NOAA)
# ----------------------------------------------------------------------------

def _posicion_solar(dia, minuto_utc):
    """Ecuación del tiempo (min) y declinación solar (rad) en un momento dado."""
    dt0 = datetime(dia.year, dia.month, dia.day, tzinfo=timezone.utc)
    jd = 2440587.5 + dt0.timestamp() / 86400 + minuto_utc / 1440
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    m = math.radians(357.52911 + t * (35999.05029 - 0.0001537 * t))
    e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    c = (math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
         + math.sin(2 * m) * (0.019993 - 0.000101 * t)
         + math.sin(3 * m) * 0.000289)
    long_ver = l0 + c
    omega = math.radians(125.04 - 1934.136 * t)
    long_app = math.radians(long_ver - 0.00569 - 0.00478 * math.sin(omega))
    oblicua = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    oblicua = math.radians(oblicua + 0.00256 * math.cos(omega))
    decl = math.asin(math.sin(oblicua) * math.sin(long_app))
    y = math.tan(oblicua / 2) ** 2
    l0r = math.radians(l0)
    ecuacion = 4 * math.degrees(
        y * math.sin(2 * l0r) - 2 * e * math.sin(m)
        + 4 * e * y * math.sin(m) * math.cos(2 * l0r)
        - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * m))
    return ecuacion, decl


def calcular_sol(dia):
    """
    Amanecer y atardecer de un día (objeto date) para la ciudad.
    Devuelve (amanecer, atardecer) en minutos desde las 00:00, hora de Argentina.
    """
    lat = math.radians(LATITUD)
    resultado = []
    for signo in (+1, -1):  # +1 = amanecer, -1 = atardecer
        minuto = 720 - 4 * LONGITUD  # primera estimación: mediodía solar (UTC)
        for _ in range(3):           # se afina repitiendo el cálculo
            ecuacion, decl = _posicion_solar(dia, minuto)
            cos_ha = (math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(decl))
                      - math.tan(lat) * math.tan(decl))
            cos_ha = max(-1.0, min(1.0, cos_ha))
            ha = math.degrees(math.acos(cos_ha))
            minuto = 720 - 4 * (LONGITUD + signo * ha) - ecuacion
        resultado.append(minuto + 60 * UTC_ARG)
    return tuple(resultado)


def hhmm(minutos):
    m = int(round(minutos)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def duracion(minutos):
    m = int(round(minutos))
    return f"{m // 60} h {m % 60:02d} min"


def calcular_sol_dias(fecha_texto, cantidad):
    """Amanecer, atardecer y duración del día para varios días seguidos."""
    base = datetime.strptime(fecha_texto, "%Y-%m-%d").date()
    lista = []
    for i in range(cantidad):
        dia = base + timedelta(days=i)
        amanecer, atardecer = calcular_sol(dia)
        lista.append({
            "fecha": dia.isoformat(),
            "amanecer": hhmm(amanecer),
            "atardecer": hhmm(atardecer),
            "duracion": duracion(atardecer - amanecer),
            "a_min": int(round(amanecer)),
            "t_min": int(round(atardecer)),
        })
    return lista


def sol_json(sol):
    """Amanecer y atardecer en minutos, para que la página sepa en qué momento del día está."""
    return json.dumps([{"f": s["fecha"], "a": s["a_min"], "t": s["t_min"]} for s in sol],
                      separators=(",", ":"))


# ----------------------------------------------------------------------------
# Formato y HTML
# ----------------------------------------------------------------------------

def num(x, decimales=0):
    """Formatea un número con coma decimal (estilo argentino)."""
    return f"{x:.{decimales}f}".replace(".", ",")


def etiqueta_fecha(fecha_texto):
    f = datetime.strptime(fecha_texto, "%Y-%m-%d")
    hoy = datetime.now(ZONA_ARG).date()
    if f.date() == hoy:
        dia = "Hoy"
    elif f.date() == hoy + timedelta(days=1):
        dia = "Mañana"
    else:
        dia = DIAS[f.weekday()].capitalize()
    return dia, f"{f.day} de {MESES[f.month - 1]}"


def dia_relativo(fecha_texto):
    """'de hoy', 'de mañana' o 'del sábado' (para decir hasta cuándo llega la tabla)."""
    dia, _ = etiqueta_fecha(fecha_texto)
    if dia == "Hoy":
        return "de hoy"
    if dia == "Mañana":
        return "de mañana"
    return "del " + dia.lower()


def icono(lluvia_mm):
    if lluvia_mm < 1:
        return "☀️"
    if lluvia_mm < 10:
        return "🌦️"
    return "🌧️"


def aviso_discrepancia(d):
    if not d["discrepan"]:
        return ""
    return ('<p class="aviso">⚠️ Los modelos discrepan bastante este día: '
            'tomá el pronóstico con cautela.</p>')


def linea_uv_viento(d):
    """Índice UV máximo y viento máximo del día, con su categoría."""
    partes = []
    if d.get("uv_max") is not None:
        c = categoria_uv(d["uv_max"])
        partes.append(f'UV máx <strong>{num(d["uv_max"])}</strong> '
                      f'<span class="chip c{c}">{UV_CATEGORIAS[c]}</span>')
    if d.get("viento_max") is not None:
        c = categoria_viento(d["viento_max"])
        texto = f'Viento hasta <strong>{num(d["viento_max"])} km/h</strong>'
        if d.get("rafaga_max") is not None:
            texto += f' (ráfagas {num(d["rafaga_max"])})'
        partes.append(f'{texto} <span class="chip w{c}">{VIENTO_CATEGORIAS[c]}</span>')
    if not partes:
        return ""
    return '<p class="uvv">' + "<br>".join(partes) + "</p>"


def tarjeta_hoy_html(d, sol_hoy):
    """Resumen del día de hoy: máxima, mínima, sensación térmica, lluvia, UV, viento y sol."""
    dia, fecha = etiqueta_fecha(d["fecha"])
    lmin, lmax = d["lluvia_rango"]
    tmax_min, tmax_max = d["tmax_rango"]

    if d["modelos_con_lluvia"] > 0:
        lluvia = (f'Lluvia prevista: <strong>{num(d["lluvia"], 1)} mm</strong><br>'
                  f'<span class="chico">{d["modelos_con_lluvia"]} de {d["modelos_total"]} '
                  f'modelos prevén lluvia (según el modelo, entre {num(lmin, 1)} y {num(lmax, 1)} mm)</span>')
    else:
        lluvia = 'Sin lluvia prevista'

    sens = ""
    if d["sens_max"] is not None and d["sens_min"] is not None:
        sens = (f'<p class="sens">Sensación térmica: máx {num(d["sens_max"])}° · '
                f'mín {num(d["sens_min"])}°</p>')

    amplitud = (f'<p class="sens">Amplitud térmica: '
                f'{round(d["tmax"]) - round(d["tmin"])}°</p>')

    sol = ""
    if sol_hoy:
        sol = (f'<p class="sens">🌅 Amanecer {sol_hoy["amanecer"]} · '
               f'🌇 Atardecer {sol_hoy["atardecer"]}</p>')

    return f"""
    <article class="tarjeta">
      <div class="cabecera">
        <div><h2>Resumen de {dia.lower()}</h2><p class="fecha">{fecha}</p></div>
        <div class="icono" aria-hidden="true">{icono(d["lluvia"])}</div>
      </div>
      <p class="temps"><span class="max">{num(d["tmax"])}°</span>
         <span class="min">mín {num(d["tmin"])}°</span></p>
      {sens}
      {amplitud}
      {sol}
      {linea_uv_viento(d)}
      <p class="rango">Máxima entre {num(tmax_min)}° y {num(tmax_max)}° según el modelo</p>
      <p class="lluvia">{lluvia}</p>
      {aviso_discrepancia(d)}
    </article>"""


def horas_html(ventana):
    """
    Tabla de las próximas 24 horas, empezando en la hora que está transcurriendo.
    Esta versión sirve de base; al abrir la página, el navegador la vuelve a armar
    con la hora exacta de ese momento (ver el JavaScript de la plantilla).
    """
    if not ventana:
        return ""
    primero, ultimo = ventana[0], ventana[-1]
    subtitulo = (f'Desde las {primero["hora"]:02d}:00 {dia_relativo(primero["fecha"])} '
                 f'hasta las {ultimo["hora"]:02d}:00 {dia_relativo(ultimo["fecha"])}')
    filas, anterior = [], None
    for h in ventana:
        if anterior is not None and h["fecha"] != anterior:
            dia, fecha = etiqueta_fecha(h["fecha"])
            filas.append(f'<div class="fila-dia">{dia} · {fecha}</div>')
        anterior = h["fecha"]
        sens_txt = "-" if h["sens"] is None else f'{num(h["sens"])}°'
        filas.append(
            f'<div class="fila" data-hora="{h["hora"]}">'
            f'<span class="h">{h["hora"]:02d}:00</span>'
            f'<span class="t">{num(h["temp"])}°</span>'
            f'<span class="s">{sens_txt}</span>'
            f'<span class="barra"><i style="width:{h["prob"]}%"></i></span>'
            f'<span class="p">{h["prob"]}%</span>'
            f'<span class="mm">{num(h["lluvia_mm"], 1)} mm</span>'
            f'</div>')
    return f"""
    <section class="tarjeta" id="horas">
      <h2>Próximas 24 horas</h2>
      <p class="fecha" id="horas-sub">{subtitulo}</p>
      <div class="fila encabezado">
        <span class="h">Hora</span><span class="t">Temp.</span><span class="s">Sens.</span>
        <span class="barra-titulo">Prob. de lluvia</span>
        <span class="p"></span><span class="mm">Lluvia</span>
      </div>
      <div id="horas-filas">{"".join(filas)}</div>
    </section>"""


def semana_html(dias, fecha_hoy, cantidad_modelos):
    """Máxima, mínima, probabilidad de lluvia, UV y viento de cada uno de los 7 días siguientes."""
    futuros = [d for d in dias if d["fecha"] > fecha_hoy][:7]
    if not futuros:
        return '<p class="chico">No hay datos para los próximos días.</p>'

    tarjetas = []
    for d in futuros:
        dia, fecha = etiqueta_fecha(d["fecha"])
        if d["modelos_con_lluvia"] > 0:
            detalle = f'Lluvia esperada: {num(d["lluvia"], 1)} mm'
        else:
            detalle = "Sin lluvia esperada"
        if d["modelos_total"] < cantidad_modelos:
            detalle += (f' · basado en {d["modelos_total"]} de {cantidad_modelos} modelos '
                        f'(los demás no llegan a este día)')
        tarjetas.append(f"""
    <article class="tarjeta">
      <div class="cabecera">
        <div><h2>{dia}</h2><p class="fecha">{fecha}</p></div>
        <div class="icono" aria-hidden="true">{icono(d["lluvia"])}</div>
      </div>
      <p class="temps"><span class="max">{num(d["tmax"])}°</span>
         <span class="min">mín {num(d["tmin"])}°</span></p>
      <p class="chico amplitud">Amplitud térmica: {round(d["tmax"]) - round(d["tmin"])}°</p>
      <div class="prob-fila"><span>Probabilidad de lluvia</span><strong>{d["prob"]}%</strong></div>
      <div class="barra"><i style="width:{d["prob"]}%"></i></div>
      <p class="chico detalle">{detalle}</p>
      {linea_uv_viento(d)}
      {aviso_discrepancia(d)}
    </article>""")
    return "\n".join(tarjetas)


def sol_html(sol):
    """Hora exacta de amanecer y atardecer de hoy y de los días siguientes."""
    if not sol:
        return ""
    hoy = sol[0]
    f = datetime.strptime(hoy["fecha"], "%Y-%m-%d")
    titulo = f"{DIAS[f.weekday()]} {f.day} de {MESES[f.month - 1]}"
    filas = []
    for s in sol:
        dia, _ = etiqueta_fecha(s["fecha"])
        fecha = datetime.strptime(s["fecha"], "%Y-%m-%d")
        corta = f"{fecha.day}/{fecha.month}"
        filas.append(f'<tr><th scope="row">{dia}<br><span class="chico">{corta}</span></th>'
                     f'<td>{s["amanecer"]}</td><td>{s["atardecer"]}</td>'
                     f'<td>{s["duracion"]}</td></tr>')
    return f"""
    <section class="tarjeta">
      <h2>Amanecer y atardecer</h2>
      <p class="fecha">{titulo}</p>
      <div class="sol-grande">
        <div><div class="sol-icono" aria-hidden="true">🌅</div>
             <div class="sol-hora">{hoy["amanecer"]}</div>
             <div class="chico">Sale el sol</div></div>
        <div><div class="sol-icono" aria-hidden="true">🌇</div>
             <div class="sol-hora">{hoy["atardecer"]}</div>
             <div class="chico">Se pone el sol</div></div>
      </div>
      <p class="duracion">El día dura <strong>{hoy["duracion"]}</strong></p>
    </section>
    <section class="tarjeta">
      <h2>Próximos días</h2>
      <div class="tabla-scroll">
        <table class="sol-tabla">
          <thead><tr><th scope="col">Día</th><th scope="col">Amanecer</th>
            <th scope="col">Atardecer</th><th scope="col">Duración</th></tr></thead>
          <tbody>{"".join(filas)}</tbody>
        </table>
      </div>
    </section>"""


PLANTILLA = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Clima en San Francisco, Córdoba</title>
<link rel="manifest" href="manifest.json">
<meta name="theme-color" content="#1f6feb">
<link rel="icon" href="icon-192.png">
<link rel="apple-touch-icon" href="icon-192.png">
<script>document.documentElement.className = 'js';</script>
<style>
  :root {
    --fondo: #f3f6fa; --tarjeta: #ffffff; --texto: #1b2733; --suave: #5b6b7a;
    --acento: #1f6feb; --aviso-fondo: #fff4d6; --aviso-texto: #6b4b00; --borde: #dde4ec;
    --barra-fondo: #e3eaf2; --ahora: #e8f1ff; --menu-ancho: 280px; --acento-texto: #ffffff;
    /* Colores del cielo: el JavaScript los cambia según la hora y el clima */
    --cielo-a: #1757b5; --cielo-b: #7cc0fa; --texto-cielo: #ffffff;
    color-scheme: light dark;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --fondo: #0f1620; --tarjeta: #18222e; --texto: #e8eef4; --suave: #9fb0c0;
      --acento: #6aa5ff; --aviso-fondo: #3a2f10; --aviso-texto: #ffd982; --borde: #2a3746;
      --barra-fondo: #263445; --ahora: #1d3250; --acento-texto: #0b1b33;
    }
  }
  * { box-sizing: border-box; }
  html { background: var(--cielo-b); }
  body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         color: var(--texto); line-height: 1.4; position: relative; }
  /* Fondo de cielo: un degradé fijo detrás de todo el contenido */
  body::before { content: ""; position: fixed; inset: 0; z-index: -1;
                 background: linear-gradient(180deg, var(--cielo-a), var(--cielo-b)); }
  main { max-width: 640px; margin: 0 auto; padding: 16px 16px 40px; }
  h1 { font-size: 1.4rem; margin: 8px 0 4px; }
  .sub { margin: 0 0 16px; font-size: .95rem; }
  h1, .sub, .titulo-vista { color: var(--texto-cielo); text-shadow: 0 1px 3px rgba(0, 0, 0, .3); }
  .titulo-vista { font-size: 1.1rem; margin: 0 0 10px; }

  /* Barra superior y menú lateral */
  .barra-sup { position: sticky; top: 0; z-index: 10; display: flex; align-items: center; gap: 10px;
               padding: 8px 12px; background: var(--tarjeta); border-bottom: 1px solid var(--borde); }
  .menu-btn { border: 0; background: transparent; color: var(--texto); font-size: 1.6rem;
              line-height: 1; padding: 6px 10px; border-radius: 10px; cursor: pointer; }
  .titulo-sup { font-weight: 700; font-size: 1.05rem; }
  .menu { position: fixed; top: 0; left: 0; bottom: 0; width: var(--menu-ancho); max-width: 82vw;
          background: var(--tarjeta); border-right: 1px solid var(--borde); padding: 18px 12px;
          transform: translateX(-100%); transition: transform .2s ease; z-index: 30; overflow-y: auto; }
  .menu.abierto { transform: none; }
  .fondo-menu { position: fixed; inset: 0; background: rgba(0, 0, 0, .45); z-index: 20; }
  .menu-titulo { margin: 4px 10px 14px; font-weight: 700; }
  .menu a { display: block; padding: 12px 14px; margin-bottom: 4px; border-radius: 12px;
            color: var(--texto); text-decoration: none; font-size: 1.05rem; }
  .menu a.actual { background: var(--ahora); color: var(--acento); font-weight: 700; }
  .menu-btn:focus-visible, .menu a:focus-visible { outline: 2px solid var(--acento); outline-offset: 2px; }
  @media (min-width: 900px) {
    body { padding-left: var(--menu-ancho); }
    .barra-sup, .fondo-menu { display: none; }
    .menu { transform: none; max-width: none; }
    main { padding-top: 28px; }
  }
  @media (prefers-reduced-motion: reduce) { .menu { transition: none; } }

  /* Secciones: con JavaScript se muestra una sola a la vez */
  html.js .vista { display: none; }
  html.js .vista.activa { display: block; }

  /* Tarjetas */
  .tarjeta { background: var(--tarjeta); border: 1px solid var(--borde);
             border-radius: 16px; padding: 16px; margin-bottom: 14px; }
  .cabecera { display: flex; justify-content: space-between; align-items: center; }
  h2 { font-size: 1.1rem; margin: 0; }
  .fecha { margin: 0; color: var(--suave); font-size: .9rem; }
  .icono { font-size: 2.2rem; }
  .temps { margin: 8px 0 2px; }
  .max { font-size: 2.4rem; font-weight: 700; }
  .min { margin-left: 10px; color: var(--suave); font-size: 1.1rem; }
  .sens { margin: 0 0 4px; font-size: .95rem; }
  .rango { margin: 0 0 10px; color: var(--suave); font-size: .85rem; }
  .lluvia { margin: 0; }
  .chico { color: var(--suave); font-size: .85rem; }
  .detalle { margin: 8px 0 0; }
  .uvv { margin: 8px 0 6px; font-size: .92rem; line-height: 1.7; }
  .aviso { margin: 12px 0 0; padding: 8px 12px; border-radius: 10px;
           background: var(--aviso-fondo); color: var(--aviso-texto); font-size: .9rem; }
  #aviso-viejo { margin: 0 0 14px; }
  .prob-fila { display: flex; justify-content: space-between; margin: 10px 0 6px; }

  /* Etiquetas de color (UV y viento) */
  .chip { display: inline-block; padding: 1px 10px; border-radius: 999px; font-size: .78rem;
          font-weight: 700; color: #1b2733; text-align: center; }
  .c0, .w0 { background: #7bd88f; }
  .c1 { background: #ffe066; }
  .c2 { background: #ffb347; }
  .c3 { background: #ff7b6b; }
  .c4 { background: #c792ea; }
  .w1 { background: #c4e86a; }
  .w2 { background: #ffe066; }
  .w3 { background: #ffb347; }
  .w4 { background: #ff7b6b; }
  .h0 { background: #ffd9a0; }
  .h1 { background: #7bd88f; }
  .h2 { background: #9ecbff; }
  .h3 { background: #7aa8ff; }
  .r0 { background: #bfe0ff; }
  .r1 { background: #8fc2ff; }
  .r2 { background: #6aa5ff; }
  .r3 { background: #c792ea; }
  .sube { background: #ffcfa8; }
  .baja { background: #bcd8ff; }

  /* Recomendaciones y panel "Ahora" */
  .reco { list-style: none; margin: 10px 0 0; padding: 0; }
  .reco li { display: flex; gap: 10px; padding: 9px 0; border-bottom: 1px solid var(--borde); }
  .reco li:last-child { border-bottom: 0; padding-bottom: 0; }
  .reco-ico { font-size: 1.3rem; line-height: 1.35; }
  .ahora-cab { display: flex; align-items: center; gap: 14px; margin-top: 8px; }
  .ahora-icono { font-size: 2.6rem; line-height: 1; }
  .ahora-cab p { margin: 2px 0 0; }
  .indicadores { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 14px; }
  .ind { display: flex; flex-direction: column; align-items: flex-start; gap: 5px;
         border: 1px solid var(--borde); border-radius: 12px; padding: 10px; background: var(--fondo); }
  .ind-etq { color: var(--suave); font-size: .78rem; font-weight: 600; }
  .ind-valor { font-size: 1.6rem; font-weight: 700; line-height: 1.1; }
  .ind-valor small { font-size: .85rem; font-weight: 600; }

  /* Amplitud térmica */
  .sel-dias { display: flex; gap: 8px; overflow-x: auto; padding: 12px 0 4px; }
  .dia-btn { flex: 0 0 auto; border: 1px solid var(--borde); background: var(--fondo); color: var(--texto);
             border-radius: 999px; padding: 7px 14px; font-size: .9rem; cursor: pointer; white-space: nowrap; }
  .dia-btn.activo { background: var(--acento); border-color: var(--acento); color: var(--acento-texto); font-weight: 700; }
  .dia-btn:focus-visible { outline: 2px solid var(--acento); outline-offset: 2px; }
  .amp-tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 12px 0; }
  .tile { border: 1px solid var(--borde); border-radius: 12px; padding: 8px 6px; text-align: center; background: var(--fondo); }
  .tile b { display: block; font-size: 1.5rem; line-height: 1.2; }
  .tile small { display: block; color: var(--suave); font-size: .72rem; }
  .tile.amp { background: var(--ahora); border-color: var(--acento); }
  .grafico { color: var(--texto); }
  .grafico svg { width: 100%; height: auto; display: block; }
  .amp-lectura { min-height: 1.5em; margin: 6px 0 0; text-align: center; font-size: .95rem; font-weight: 600; }
  .tramos { list-style: none; margin: 10px 0 12px; padding: 0; }
  .tramos li { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 8px 0; border-top: 1px solid var(--borde); font-size: .92rem; }
  .tramos .chip { min-width: 92px; font-size: .85rem; }
  .amplitud { margin: 0 0 4px; }

  /* Hora por hora */
  .fila { display: grid; grid-template-columns: 3.2rem 2.6rem 2.6rem 1fr 2.6rem 3.6rem;
          align-items: center; gap: 6px; padding: 6px 8px; border-radius: 10px; font-size: .95rem; }
  .fila.encabezado { margin-top: 12px; color: var(--suave); font-size: .78rem;
                     border-bottom: 1px solid var(--borde); border-radius: 0; }
  .fila .t { font-weight: 700; text-align: right; }
  .fila .s { text-align: right; color: var(--suave); }
  .fila .p { text-align: right; }
  .fila .mm { text-align: right; color: var(--suave); font-size: .85rem; }
  .barra, .barra-titulo { min-width: 0; }
  .barra-titulo { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .barra { height: 10px; background: var(--barra-fondo); border-radius: 6px; overflow: hidden; }
  .barra i { display: block; height: 100%; background: var(--acento); border-radius: 6px; }
  .fila-dia { margin: 10px 0 2px; padding: 4px 8px; font-size: .8rem; font-weight: 700;
              color: var(--acento); border-bottom: 1px solid var(--borde); }
  .fila.ahora { background: var(--ahora); font-weight: 600; }
  .fila.ahora .h::after { content: " · ahora"; font-size: .7rem; color: var(--acento); }

  /* Amanecer y atardecer */
  .sol-grande { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; text-align: center; margin: 16px 0 8px; }
  .sol-icono { font-size: 2rem; }
  .sol-hora { font-size: 2.2rem; font-weight: 700; }
  .duracion { text-align: center; margin: 8px 0 0; }
  .tabla-scroll { overflow-x: auto; margin-top: 10px; }
  .sol-tabla { width: 100%; border-collapse: collapse; font-size: .85rem; }
  .sol-tabla th, .sol-tabla td { padding: 8px 4px; text-align: right; border-bottom: 1px solid var(--borde); white-space: nowrap; }
  .sol-tabla th:first-child { text-align: left; font-weight: 600; }
  .sol-tabla thead th { color: var(--suave); font-size: .8rem; font-weight: 600; }

  .instalar { width: 100%; margin: 0 0 14px; padding: 12px 14px; border: 0; border-radius: 12px;
              background: #1f6feb; color: #fff; font-size: 1rem; font-weight: 600; cursor: pointer; }
  .instalar[hidden] { display: none; }
  @media (max-width: 420px) {
    .fila { grid-template-columns: 3rem 2.4rem 2.4rem 1fr 2.4rem; font-size: .9rem; }
    .fila .mm { display: none; }
  }
  .pie { background: var(--tarjeta); border: 1px solid var(--borde); border-radius: 16px;
         padding: 16px; color: var(--suave); font-size: .82rem; margin-top: 24px; }
  .pie a { color: var(--acento); }
  .pie p { margin: 0 0 10px; }
  .pie p:last-child { margin-bottom: 0; }
</style>
</head>
<body>
<header class="barra-sup">
  <button id="menu-btn" class="menu-btn" aria-label="Abrir el menú" aria-expanded="false" aria-controls="menu">☰</button>
  <span id="titulo-sup" class="titulo-sup">Hoy</span>
</header>
<div id="fondo-menu" class="fondo-menu" hidden></div>
<nav id="menu" class="menu" aria-label="Secciones">
  <p class="menu-titulo">San Francisco, Córdoba</p>
  <a href="#hoy" data-seccion="hoy">🌡️ Hoy</a>
  <a href="#semana" data-seccion="semana">📅 Semana</a>
  <a href="#amplitud" data-seccion="amplitud">📈 Amplitud térmica</a>
  <a href="#sol" data-seccion="sol">🌅 Amanecer / atardecer</a>
</nav>
<main data-fecha="{{FECHA}}">
  <h1>Clima en San Francisco, Córdoba</h1>
  <p class="sub">Promedio de {{CANTIDAD}} modelos meteorológicos · Actualizado {{AHORA}}</p>
  <p class="aviso" id="aviso-viejo" hidden>⚠️ Estos datos son de un día anterior.
     Conectate a internet y volvé a abrir la app para ver el pronóstico de hoy.</p>
  <button id="instalar" class="instalar" hidden>📲 Instalar la app en tu celular</button>

  <div id="vista-hoy" class="vista activa">
    <section class="tarjeta" id="recomendaciones" hidden>
      <h2>Recomendaciones</h2>
      <p class="fecha">Para las próximas 24 horas</p>
      <ul class="reco" id="recomendaciones-lista"></ul>
    </section>
    <section class="tarjeta" id="ahora" hidden>
      <h2>Ahora</h2>
      <p class="fecha" id="ahora-sub"></p>
      <div class="ahora-cab">
        <div class="ahora-icono" id="ahora-icono" aria-hidden="true"></div>
        <div>
          <span class="max" id="ahora-temp"></span><span class="min" id="ahora-sens"></span>
          <p class="chico" id="ahora-cielo"></p>
        </div>
      </div>
      <div class="indicadores">
        <div class="ind">
          <span class="ind-etq">Índice UV</span>
          <span class="ind-valor" id="uv-valor"></span>
          <span class="chip" id="uv-chip"></span>
          <span class="chico" id="uv-detalle"></span>
        </div>
        <div class="ind">
          <span class="ind-etq">Viento</span>
          <span class="ind-valor" id="viento-valor"></span>
          <span class="chip" id="viento-chip"></span>
          <span class="chico" id="viento-detalle"></span>
        </div>
        <div class="ind">
          <span class="ind-etq">Humedad</span>
          <span class="ind-valor" id="hum-valor"></span>
          <span class="chip" id="hum-chip"></span>
          <span class="chico" id="hum-detalle"></span>
        </div>
        <div class="ind">
          <span class="ind-etq">Lluvia</span>
          <span class="ind-valor" id="lluvia-valor"></span>
          <span class="chip" id="lluvia-chip"></span>
          <span class="chico" id="lluvia-detalle"></span>
        </div>
      </div>
    </section>
    {{HOY}}
  </div>

  <div id="vista-semana" class="vista">
    <h2 class="titulo-vista">Los próximos 7 días</h2>
    {{SEMANA}}
  </div>

  <div id="vista-amplitud" class="vista">
    <section class="tarjeta" id="amplitud">
      <h2>Amplitud térmica</h2>
      <p class="fecha" id="amp-sub"></p>
      <div class="sel-dias" id="amp-dias" role="group" aria-label="Elegí el día"></div>
      <div class="amp-tiles" id="amp-tiles"></div>
      <div class="grafico" id="amp-grafico"></div>
      <p class="amp-lectura" id="amp-lectura" aria-live="polite"></p>
      <ul class="tramos" id="amp-tramos"></ul>
      <p class="chico">La amplitud térmica es la diferencia entre la temperatura máxima y la mínima
         del día. Se calcula con los valores hora por hora, promediando los modelos. Las franjas
         grisadas del gráfico son de noche. Los días más lejanos son menos confiables.</p>
    </section>
  </div>

  <div id="vista-sol" class="vista">
    {{SOL}}
  </div>

  <footer class="pie">
    <p><strong>Cómo se calcula:</strong> promediamos los pronósticos de modelos de
       instituciones meteorológicas de todo el mundo. Es un pronóstico automático
       y no oficial. Todavía no medimos cuál de ellos acierta más en San Francisco,
       por eso por ahora todos pesan igual.</p>
    <p><strong>Probabilidad de lluvia:</strong> es el porcentaje de modelos que prevén
       lluvia (en la hora, en la sección Hoy; al menos 1 mm en el día, en la sección Semana).
       Si todos los modelos coinciden, marca 100%. Es una guía del grado de acuerdo entre
       ellos, no una probabilidad estadística exacta. Los días más lejanos tienen menos
       modelos y son menos confiables.</p>
    <p><strong>Sensación térmica:</strong> cómo se siente la temperatura teniendo en cuenta
       humedad, viento y sol, según el cálculo de Open-Meteo. Es un promedio de los
       modelos, igual que la temperatura.</p>
    <p><strong>Índice UV:</strong> lo publica un solo modelo (el GFS de NOAA), porque los demás
       servicios meteorológicos no lo incluyen en sus datos abiertos. Tiene en cuenta la
       nubosidad prevista. Las categorías son las de la Organización Mundial de la Salud:
       bajo (0-2), moderado (3-5), alto (6-7), muy alto (8-10) y extremo (11 o más).</p>
    <p><strong>Viento:</strong> velocidad a 10 metros de altura y dirección de la que sopla.
       Las categorías siguen la escala de Beaufort: calmo (menos de 12 km/h), brisa suave
       (12-28), brisa fresca (29-38), viento fuerte (39-61) y viento muy fuerte (62 o más).
       Las ráfagas son picos más cortos que el viento medio.</p>
    <p><strong>Humedad:</strong> humedad relativa del aire a 2 metros, promedio de los modelos.
       Las categorías son orientativas: seco (menos de 30%), confortable (30-59%),
       húmedo (60-79%) y muy húmedo (80% o más).</p>
    <p><strong>Intensidad de la lluvia:</strong> se calcula con los modelos que prevén lluvia en
       esa hora y usa la clasificación habitual de la meteorología: débil (menos de 2,5 mm por hora),
       moderada (2,5 a 7,6), fuerte (7,6 a 50) y torrencial (más de 50).</p>
    <p><strong>Recomendaciones:</strong> son sugerencias generales y automáticas según el
       pronóstico de las próximas 24 horas. No reemplazan las alertas oficiales.</p>
    <p><strong>Fondo:</strong> cambia según la hora del día (amanecer y atardecer reales de
       la ciudad) y el clima del momento.</p>
    <p><strong>Amanecer y atardecer:</strong> se calculan astronómicamente para las coordenadas
       de la ciudad, en hora de Argentina. Pueden variar unos segundos según el relieve.</p>
    <p><strong>Alertas oficiales:</strong> ante tormentas fuertes, granizo o vientos,
       consultá siempre al <a href="https://www.smn.gob.ar">Servicio Meteorológico Nacional</a>.</p>
    <p><strong>Créditos:</strong> modelos de {{CREDITOS}}.
       Datos obtenidos a través de <a href="https://open-meteo.com">Open-Meteo.com</a>
       (licencia CC BY 4.0).</p>
  </footer>
</main>
<script type="application/json" id="datos-horas">{{DATOS_HORAS}}</script>
<script type="application/json" id="datos-sol">{{DATOS_SOL}}</script>
<script>
(function () {
  // ---------------------------------------------------------------------------
  // Menú lateral y secciones (Hoy, Semana, Amanecer / atardecer)
  // ---------------------------------------------------------------------------
  var vistas = ['hoy', 'semana', 'amplitud', 'sol'];
  var nombres = { hoy: 'Hoy', semana: 'Semana', amplitud: 'Amplitud térmica', sol: 'Amanecer / atardecer' };
  var menu = document.getElementById('menu');
  var fondoMenu = document.getElementById('fondo-menu');
  var boton = document.getElementById('menu-btn');
  var titulo = document.getElementById('titulo-sup');

  function cerrar() {
    menu.classList.remove('abierto');
    fondoMenu.hidden = true;
    boton.setAttribute('aria-expanded', 'false');
  }
  function abrir() {
    menu.classList.add('abierto');
    fondoMenu.hidden = false;
    boton.setAttribute('aria-expanded', 'true');
  }
  boton.addEventListener('click', function () {
    if (menu.classList.contains('abierto')) cerrar(); else abrir();
  });
  fondoMenu.addEventListener('click', cerrar);
  menu.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('a')) cerrar();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') cerrar();
  });

  function mostrar() {
    var nombre = (location.hash || '#hoy').slice(1);
    if (vistas.indexOf(nombre) < 0) nombre = 'hoy';
    for (var i = 0; i < vistas.length; i++) {
      var v = vistas[i];
      document.getElementById('vista-' + v).classList.toggle('activa', v === nombre);
      var enlace = menu.querySelector('a[data-seccion="' + v + '"]');
      enlace.classList.toggle('actual', v === nombre);
      if (v === nombre) enlace.setAttribute('aria-current', 'page');
      else enlace.removeAttribute('aria-current');
    }
    titulo.textContent = nombres[nombre];
    window.scrollTo(0, 0);
    cerrar();
  }
  window.addEventListener('hashchange', mostrar);
  mostrar();

  // ---------------------------------------------------------------------------
  // Datos y utilidades. Se usa siempre la hora de Argentina (UTC-3, sin horario
  // de verano), aunque el celular esté configurado en otra zona.
  // ---------------------------------------------------------------------------
  var DIAS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
  var MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
               'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
  var principal = document.querySelector('main');
  var avisoViejo = document.getElementById('aviso-viejo');

  function leer(id) {
    try { return JSON.parse(document.getElementById(id).textContent); } catch (e) { return []; }
  }
  var datos = leer('datos-horas');
  var sol = leer('datos-sol');

  function dos(n) { return (n < 10 ? '0' : '') + n; }
  function fechaTexto(d) { return d.getUTCFullYear() + '-' + dos(d.getUTCMonth() + 1) + '-' + dos(d.getUTCDate()); }
  function ahoraArgentina() {
    var d = new Date(Date.now() - 3 * 3600 * 1000);
    return { f: fechaTexto(d), h: d.getUTCHours(), m: d.getUTCMinutes() };
  }
  function sumarDias(f, n) {
    var p = f.split('-');
    return fechaTexto(new Date(Date.UTC(+p[0], +p[1] - 1, +p[2] + n)));
  }
  function diaSemana(f) {
    var p = f.split('-');
    return DIAS[new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])).getUTCDay()];
  }
  function nombreDia(f, hoy) {
    if (f === hoy) return 'Hoy';
    if (f === sumarDias(hoy, 1)) return 'Mañana';
    var s = diaSemana(f);
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  function relativo(f, hoy) {
    if (f === hoy) return 'de hoy';
    if (f === sumarDias(hoy, 1)) return 'de mañana';
    return 'del ' + diaSemana(f);
  }
  function fechaLarga(f) { var p = f.split('-'); return (+p[2]) + ' de ' + MESES[+p[1] - 1]; }

  // "esta tarde", "mañana por la mañana", "de madrugada"...
  function parte(f, h, hoy) {
    var p = h < 6 ? 'madrugada' : h < 12 ? 'manana' : h < 20 ? 'tarde' : 'noche';
    if (f === hoy) {
      return { madrugada: 'de madrugada', manana: 'esta mañana', tarde: 'esta tarde', noche: 'esta noche' }[p];
    }
    var dia = f === sumarDias(hoy, 1) ? 'mañana' : 'el ' + diaSemana(f);
    return { madrugada: dia + ' de madrugada', manana: dia + ' por la mañana',
             tarde: dia + ' por la tarde', noche: dia + ' por la noche' }[p];
  }

  // Categorías (las mismas que usa el script de Python)
  var UV_NOMBRES = ['Bajo', 'Moderado', 'Alto', 'Muy alto', 'Extremo'];
  var VIENTO_NOMBRES = ['Calmo', 'Brisa suave', 'Brisa fresca', 'Viento fuerte', 'Viento muy fuerte'];
  function catUV(u) { u = Math.round(u); return u < 3 ? 0 : u < 6 ? 1 : u < 8 ? 2 : u < 11 ? 3 : 4; }
  function catViento(v) { v = Math.round(v); return v < 12 ? 0 : v < 29 ? 1 : v < 39 ? 2 : v < 62 ? 3 : 4; }
  var PUNTOS = ['norte', 'noreste', 'este', 'sureste', 'sur', 'suroeste', 'oeste', 'noroeste'];
  function punto(g) { return PUNTOS[Math.round(g / 45) % 8]; }
  // Lluvia: clasificación habitual por mm de lluvia por hora
  var LLUVIA_NOMBRES = ['Débil', 'Moderada', 'Fuerte', 'Torrencial'];
  function catLluvia(mm) { return mm < 2.5 ? 0 : mm < 7.6 ? 1 : mm < 50 ? 2 : 3; }
  // Humedad relativa: categorías orientativas
  var HUMEDAD_NOMBRES = ['Seco', 'Confortable', 'Húmedo', 'Muy húmedo'];
  function catHumedad(h) { h = Math.round(h); return h < 30 ? 0 : h < 60 ? 1 : h < 80 ? 2 : 3; }
  function coma(x, dec) { return x.toFixed(dec).replace('.', ','); }

  function extremo(lista, valor, mayor) {   // {v, d} del máximo (o mínimo), ignorando datos vacíos
    var mejor = null;
    for (var i = 0; i < lista.length; i++) {
      var x = valor(lista[i]);
      if (x === null || x === undefined) continue;
      if (mejor === null || (mayor ? x > mejor.v : x < mejor.v)) mejor = { v: x, d: lista[i] };
    }
    return mejor;
  }
  function rachas(lista, cumple) {          // tramos de horas seguidas que cumplen una condición
    var res = [], ini = -1;
    for (var i = 0; i < lista.length; i++) {
      if (cumple(lista[i])) { if (ini < 0) ini = i; }
      else if (ini >= 0) { res.push({ i: ini, j: i - 1 }); ini = -1; }
    }
    if (ini >= 0) res.push({ i: ini, j: lista.length - 1 });
    return res;
  }
  function hastaLas(d) { return dos((d.h + 1) % 24) + ':00'; }

  function buscar(f, h) {
    for (var i = 0; i < datos.length; i++) if (datos[i].f === f && datos[i].h === h) return datos[i];
    return null;
  }
  function ventanaDe(a) {
    return datos.filter(function (d) { return d.f > a.f || (d.f === a.f && d.h >= a.h); }).slice(0, 24);
  }
  function solDe(f) {
    for (var i = 0; i < sol.length; i++) if (sol[i].f === f) return sol[i];
    return null;
  }
  function esDeNoche(a) {
    var s = solDe(a.f), min = a.h * 60 + a.m;
    return s ? (min < s.a || min >= s.t) : (a.h < 6 || a.h >= 20);
  }

  // ---------------------------------------------------------------------------
  // Fondo: cambia según la hora del día (con el amanecer y atardecer reales) y el clima
  // ---------------------------------------------------------------------------
  var TEMAS = {
    noche:     { despejado: ['#0b1530', '#27408b'], nublado: ['#141a26', '#3a4558'] },
    amanecer:  { despejado: ['#34428a', '#ffb07c'], nublado: ['#434c68', '#b89c90'] },
    dia:       { despejado: ['#1757b5', '#7cc0fa'], nublado: ['#4a5d70', '#b4c3d1'], lluvia: ['#44566a', '#8da1b2'] },
    atardecer: { despejado: ['#2c3b82', '#ff8d5a'], nublado: ['#3d4560', '#bb8e7d'] }
  };
  function faseDelDia(a) {
    var s = solDe(a.f), min = a.h * 60 + a.m;
    if (!s) return (a.h >= 7 && a.h < 19) ? 'dia' : 'noche';
    if (min < s.a - 40) return 'noche';
    if (min < s.a + 50) return 'amanecer';
    if (min < s.t - 60) return 'dia';
    if (min < s.t + 45) return 'atardecer';
    return 'noche';
  }
  function climaDe(fila) {
    if (!fila) return 'despejado';
    if (fila.p >= 60) return 'lluvia';
    if (fila.n !== null && fila.n >= 65) return 'nublado';
    return 'despejado';
  }
  function aplicarTema(a, fila) {
    var fase = faseDelDia(a), clima = climaDe(fila);
    var colores = TEMAS[fase][clima] || TEMAS[fase].nublado;
    var raiz = document.documentElement;
    raiz.style.setProperty('--cielo-a', colores[0]);
    raiz.style.setProperty('--cielo-b', colores[1]);
    raiz.setAttribute('data-fase', fase);
    raiz.setAttribute('data-clima', clima);
  }

  // ---------------------------------------------------------------------------
  // Panel "Ahora": cielo, temperatura, índice UV y viento de la hora en curso
  // ---------------------------------------------------------------------------
  function cielo(fila, noche) {
    if (fila.p >= 60) return { icono: '🌧️', texto: 'Lluvia probable' };
    if (fila.p >= 40) return { icono: '🌦️', texto: 'Posibilidad de lluvia' };
    var n = fila.n;
    if (n === null) return { icono: noche ? '🌙' : '🌤️', texto: 'Sin dato de nubosidad' };
    if (n < 15) return { icono: noche ? '🌙' : '☀️', texto: 'Despejado' };
    if (n < 35) return { icono: noche ? '🌙' : '🌤️', texto: 'Poco nublado' };
    if (n < 65) return { icono: noche ? '☁️' : '⛅', texto: 'Parcialmente nublado' };
    if (n < 90) return { icono: '☁️', texto: 'Nublado' };
    return { icono: '☁️', texto: 'Cielo cubierto' };
  }

  function panelAhora(a, fila) {
    var seccion = document.getElementById('ahora');
    if (!fila) { seccion.hidden = true; return; }
    seccion.hidden = false;
    var noche = esDeNoche(a);
    var c = cielo(fila, noche);
    document.getElementById('ahora-icono').textContent = c.icono;
    document.getElementById('ahora-temp').textContent = Math.round(fila.t) + '°';
    document.getElementById('ahora-sens').textContent = fila.s === null ? '' : 'sensación ' + Math.round(fila.s) + '°';
    document.getElementById('ahora-cielo').textContent = c.texto;

    var uvValor = document.getElementById('uv-valor'), uvChip = document.getElementById('uv-chip');
    var uvDetalle = document.getElementById('uv-detalle');
    if (fila.u === null) {
      uvValor.textContent = '—'; uvChip.hidden = true; uvDetalle.textContent = 'Sin datos de UV';
    } else {
      var u = Math.round(fila.u), cu = catUV(fila.u);
      uvValor.textContent = u;
      uvChip.hidden = false; uvChip.className = 'chip c' + cu; uvChip.textContent = UV_NOMBRES[cu];
      var hoyFilas = datos.filter(function (d) { return d.f === a.f; });
      var pico = extremo(hoyFilas, function (d) { return d.u; }, true);
      if (noche && u === 0) uvDetalle.textContent = 'De noche no hay radiación UV.';
      else if (pico) uvDetalle.textContent = 'Máximo de hoy: ' + Math.round(pico.v) + ' a las ' + dos(pico.d.h) + ':00';
      else uvDetalle.textContent = '';
    }

    var vValor = document.getElementById('viento-valor'), vChip = document.getElementById('viento-chip');
    var vDetalle = document.getElementById('viento-detalle');
    if (fila.v === null) {
      vValor.textContent = '—'; vChip.hidden = true; vDetalle.textContent = 'Sin datos de viento';
    } else {
      var cv = catViento(fila.v);
      vValor.innerHTML = Math.round(fila.v) + ' <small>km/h</small>';
      vChip.hidden = false; vChip.className = 'chip w' + cv; vChip.textContent = VIENTO_NOMBRES[cv];
      var detalle = fila.d === null ? '' : 'Del ' + punto(fila.d);
      if (fila.r !== null) detalle += (detalle ? ' · ' : '') + 'ráfagas de ' + Math.round(fila.r) + ' km/h';
      vDetalle.textContent = detalle;
    }

    // Humedad
    var hValor = document.getElementById('hum-valor'), hChip = document.getElementById('hum-chip');
    var hDetalle = document.getElementById('hum-detalle');
    if (fila.hu === null || fila.hu === undefined) {
      hValor.textContent = '—'; hChip.hidden = true; hDetalle.textContent = 'Sin datos de humedad';
    } else {
      var ch = catHumedad(fila.hu);
      hValor.innerHTML = Math.round(fila.hu) + ' <small>%</small>';
      hChip.hidden = false; hChip.className = 'chip h' + ch; hChip.textContent = HUMEDAD_NOMBRES[ch];
      var delDia = datos.filter(function (d) { return d.f === a.f && d.hu !== null && d.hu !== undefined; });
      var hMin = extremo(delDia, function (d) { return d.hu; }, false);
      var hMax = extremo(delDia, function (d) { return d.hu; }, true);
      hDetalle.textContent = hMin ? 'Hoy entre ' + Math.round(hMin.v) + '% y ' + Math.round(hMax.v) + '%' : '';
    }

    // Lluvia: intensidad si está lloviendo (3 de cada 5 modelos o más) o si es posible (2 de 5)
    var lValor = document.getElementById('lluvia-valor'), lChip = document.getElementById('lluvia-chip');
    var lDetalle = document.getElementById('lluvia-detalle');
    var lloviendo = fila.p >= 60, posible = !lloviendo && fila.p >= 40;
    if (lloviendo || posible) {
      var mmh = fila.mi || 0, cl = catLluvia(mmh);
      lValor.innerHTML = mmh > 0 ? coma(mmh, 1) + ' <small>mm/h</small>' : (lloviendo ? 'Lluvia' : 'Posible');
      lChip.hidden = false; lChip.className = 'chip r' + cl;
      lChip.textContent = (lloviendo ? 'Lluvia ' : 'Posible lluvia ') + LLUVIA_NOMBRES[cl].toLowerCase();
      lDetalle.textContent = fila.p + '% de los modelos la prevén ahora';
    } else {
      lValor.textContent = 'Sin lluvia'; lChip.hidden = true;
      var proxima = null, vent = ventanaDe(a);
      for (var q = 1; q < vent.length; q++) { if (vent[q].p >= 60) { proxima = vent[q]; break; } }
      lDetalle.textContent = proxima
        ? 'Próxima lluvia: ' + parte(proxima.f, proxima.h, a.f) + ' (' + dos(proxima.h) + ':00)'
        : 'Sin lluvia prevista en las próximas 24 h';
    }
  }

  // ---------------------------------------------------------------------------
  // Recomendaciones rápidas para las próximas 24 horas
  // ---------------------------------------------------------------------------
  function recomendaciones(a, fila) {
    var seccion = document.getElementById('recomendaciones');
    var lista = document.getElementById('recomendaciones-lista');
    var ventana = ventanaDe(a);
    if (!ventana.length) { seccion.hidden = true; return; }
    var hoy = a.f, msgs = [], k;

    // Lluvia: se considera "lluvia" cuando 3 de cada 5 modelos (60%) o más la prevén
    var lluvia = rachas(ventana, function (d) { return d.p >= 60; });
    if (lluvia.length) {
      var partes = [];
      for (k = 0; k < lluvia.length && k < 2; k++) {
        var r = lluvia[k], r1 = ventana[r.i], r2 = ventana[r.j];
        var masFuerte = extremo(ventana.slice(r.i, r.j + 1), function (d) { return d.mi || 0; }, true);
        var adj = masFuerte && masFuerte.v > 0 ? ' ' + LLUVIA_NOMBRES[catLluvia(masFuerte.v)].toLowerCase() : '';
        partes.push('lluvia' + adj + ' ' + (r.i === 0 ? 'ahora (hasta las ' + hastaLas(r2) + ')'
                              : parte(r1.f, r1.h, hoy) + ' (de ' + dos(r1.h) + ':00 a ' + hastaLas(r2) + ')'));
      }
      msgs.push(['☔', 'Llevá paraguas: se espera ' + partes.join(', y otra vez ') + '.']);
    } else {
      var posible = null;
      for (k = 0; k < ventana.length; k++) { if (ventana[k].p >= 40) { posible = ventana[k]; break; } }
      if (posible) msgs.push(['🌦️', 'Hay chances de lluvia ' + parte(posible.f, posible.h, hoy) + ': por las dudas, llevá paraguas.']);
    }
    var fuerte = extremo(ventana, function (d) { return d.mi ? d.mi : d.mm; }, true);
    if (fuerte && fuerte.v >= 7.6 && fuerte.d.p >= 40) {
      msgs.push(['⚠️', 'Podría llover fuerte ' + parte(fuerte.d.f, fuerte.d.h, hoy) +
                 ' (unos ' + Math.round(fuerte.v) + ' mm en una hora). Manejá con cuidado y revisá las alertas del SMN.']);
    }

    // Calor y frío
    var calor = extremo(ventana, function (d) { return d.s !== null ? d.s : d.t; }, true);
    if (calor && calor.v >= 38) {
      msgs.push(['🥵', 'Calor extremo ' + parte(calor.d.f, calor.d.h, hoy) + ': sensación de hasta ' +
                 Math.round(calor.v) + '°. Tomá agua seguido y evitá el sol de las horas centrales.']);
    } else if (calor && calor.v >= 32) {
      msgs.push(['🔥', 'Mucho calor ' + parte(calor.d.f, calor.d.h, hoy) + ': sensación de hasta ' +
                 Math.round(calor.v) + '°. Tomá agua y buscá la sombra.']);
    }
    var frio = extremo(ventana, function (d) { return d.t; }, false);
    var tAhora = fila ? fila.t : ventana[0].t;
    if (frio && frio.v <= 2) {
      msgs.push(['🥶', 'Posible helada ' + parte(frio.d.f, frio.d.h, hoy) + ' (' + Math.round(frio.v) +
                 '°): abrigate bien y protegé las plantas.']);
    } else if (frio && frio.v <= 8) {
      msgs.push(['🧥', 'Hace frío ' + parte(frio.d.f, frio.d.h, hoy) + ' (' + Math.round(frio.v) + '°): abrigate bien.']);
    } else if (frio && frio.v <= 15 && tAhora - frio.v >= 7) {
      msgs.push(['🧥', 'Va a refrescar ' + parte(frio.d.f, frio.d.h, hoy) + ' (bajará a ' + Math.round(frio.v) +
                 '°): llevá una campera.']);
    }

    // Viento
    var rafaga = extremo(ventana, function (d) { return d.r; }, true);
    var rapido = extremo(ventana, function (d) { return d.v; }, true);
    if (rafaga && rafaga.v >= 70) {
      msgs.push(['🌪️', 'Ráfagas muy fuertes ' + parte(rafaga.d.f, rafaga.d.h, hoy) + ' (hasta ' + Math.round(rafaga.v) +
                 ' km/h): asegurá objetos sueltos, evitá estar bajo árboles y revisá las alertas del SMN.']);
    } else if ((rafaga && rafaga.v >= 50) || (rapido && rapido.v >= 39)) {
      var mayor = rapido && rapido.v >= 39 ? rapido : rafaga;
      msgs.push(['💨', 'Viento fuerte ' + parte(mayor.d.f, mayor.d.h, hoy) +
                 (rapido ? ' (hasta ' + Math.round(rapido.v) + ' km/h' + (rafaga ? ', ráfagas de ' + Math.round(rafaga.v) : '') + ')' : '') +
                 ': cuidado con objetos sueltos y al manejar.']);
    }

    // Radiación UV
    var uv3 = rachas(ventana, function (d) { return d.u !== null && Math.round(d.u) >= 3; });
    if (uv3.length) {
      var t3 = uv3[0], tramo = ventana.slice(t3.i, t3.j + 1);
      var pico = extremo(tramo, function (d) { return d.u; }, true);
      var p = Math.round(pico.v), d1 = ventana[t3.i], d2 = ventana[t3.j];
      var dia = d1.f === hoy ? '' : (d1.f === sumarDias(hoy, 1) ? 'mañana ' : 'el ' + diaSemana(d1.f) + ' ');
      var cuando = t3.i === 0 ? 'hasta las ' + hastaLas(d2) : dia + 'entre las ' + dos(d1.h) + ':00 y las ' + hastaLas(d2);
      if (p >= 6) {
        var uv6 = rachas(ventana, function (d) { return d.u !== null && Math.round(d.u) >= 6; })[0];
        var e1 = ventana[uv6.i], e2 = ventana[uv6.j];
        var dia6 = e1.f === hoy ? '' : (e1.f === sumarDias(hoy, 1) ? 'mañana ' : 'el ' + diaSemana(e1.f) + ' ');
        var cuando6 = uv6.i === 0 ? 'hasta las ' + hastaLas(e2) : dia6 + 'entre las ' + dos(e1.h) + ':00 y las ' + hastaLas(e2);
        if (p >= 8) {
          msgs.push(['🕶️', 'UV ' + (p >= 11 ? 'extremo' : 'muy alto') + ' (hasta ' + p + '): evitá el sol directo ' + cuando6 +
                     '. Usá protector solar, sombrero y lentes.']);
        } else {
          msgs.push(['🧴', 'UV alto (hasta ' + p + '): usá protector solar, gorra y lentes ' + cuando6 + '.']);
        }
      } else {
        msgs.push(['🧴', 'UV moderado (hasta ' + p + '): usá protector solar si vas a estar mucho al aire libre ' + cuando + '.']);
      }
    }

    if (!msgs.length) msgs.push(['👍', 'No hay nada especial para tener en cuenta por ahora: el clima viene tranquilo.']);
    var html = '';
    for (k = 0; k < msgs.length && k < 6; k++) {
      html += '<li><span class="reco-ico" aria-hidden="true">' + msgs[k][0] + '</span><span>' + msgs[k][1] + '</span></li>';
    }
    lista.innerHTML = html;
    seccion.hidden = false;
  }

  // ---------------------------------------------------------------------------
  // Próximas 24 horas, empezando por la hora que está transcurriendo
  // ---------------------------------------------------------------------------
  var contenedor = document.getElementById('horas-filas');
  var subtitulo = document.getElementById('horas-sub');

  function dibujarTabla(a) {
    if (!contenedor) return;
    var ventana = ventanaDe(a);
    if (!ventana.length) {
      contenedor.innerHTML = '<p class="chico">No hay datos para las próximas horas. ' +
                             'Conectate a internet y volvé a abrir la app.</p>';
      subtitulo.textContent = '';
      return;
    }
    var html = '', anterior = null;
    for (var i = 0; i < ventana.length; i++) {
      var d = ventana[i];
      if (anterior !== null && d.f !== anterior) {
        html += '<div class="fila-dia">' + nombreDia(d.f, a.f) + ' · ' + fechaLarga(d.f) + '</div>';
      }
      anterior = d.f;
      html += '<div class="fila' + (i === 0 ? ' ahora' : '') + '" data-hora="' + d.h + '">' +
              '<span class="h">' + dos(d.h) + ':00</span>' +
              '<span class="t">' + Math.round(d.t) + '°</span>' +
              '<span class="s">' + (d.s === null ? '-' : Math.round(d.s) + '°') + '</span>' +
              '<span class="barra"><i style="width:' + d.p + '%"></i></span>' +
              '<span class="p">' + d.p + '%</span>' +
              '<span class="mm">' + d.mm.toFixed(1).replace('.', ',') + ' mm</span>' +
              '</div>';
    }
    contenedor.innerHTML = html;
    var primero = ventana[0], ultimo = ventana[ventana.length - 1];
    subtitulo.textContent = 'Desde las ' + dos(primero.h) + ':00 ' + relativo(primero.f, a.f) +
                            ' hasta las ' + dos(ultimo.h) + ':00 ' + relativo(ultimo.f, a.f);
  }

  // ---------------------------------------------------------------------------
  // Amplitud térmica: cuánto sube y cuánto baja la temperatura a lo largo del día
  // ---------------------------------------------------------------------------
  var ampDia = null;
  var ampInteractuando = false;
  var COLOR_SUBE = '#e8590c', COLOR_BAJA = '#1c7ed6';

  function filasDelDia(f) {
    return datos.filter(function (d) { return d.f === f && d.t !== null; });
  }
  function diasConDatos(a) {
    var dias = [];
    for (var i = 0; i < datos.length; i++) {
      var f = datos[i].f;
      if (f >= a.f && dias.indexOf(f) < 0 && filasDelDia(f).length >= 12) dias.push(f);
    }
    return dias.slice(0, 7);
  }
  function pasoDeEscala(rango) {
    var pasos = [1, 2, 5, 10];
    for (var i = 0; i < pasos.length; i++) { if (rango / pasos[i] <= 6) return pasos[i]; }
    return 10;
  }
  function etiquetaBoton(f, hoy) {
    var n = nombreDia(f, hoy);
    return (n === 'Hoy' || n === 'Mañana') ? n : n + ' ' + (+f.slice(8));
  }
  // Divide el día en tramos entre los puntos clave: inicio, mínima, máxima y final
  function tramosDelDia(filas) {
    var n = filas.length, iMin = 0, iMax = 0, i;
    for (i = 1; i < n; i++) {
      if (filas[i].t < filas[iMin].t) iMin = i;
      if (filas[i].t > filas[iMax].t) iMax = i;
    }
    var claves = [0, Math.min(iMin, iMax), Math.max(iMin, iMax), n - 1], unicas = [];
    for (i = 0; i < claves.length; i++) { if (unicas.indexOf(claves[i]) < 0) unicas.push(claves[i]); }
    var tramos = [];
    for (i = 0; i < unicas.length - 1; i++) {
      tramos.push({ i: unicas[i], j: unicas[i + 1],
                    delta: Math.round(filas[unicas[i + 1]].t) - Math.round(filas[unicas[i]].t) });
    }
    return { iMin: iMin, iMax: iMax, tramos: tramos };
  }

  function dibujarAmplitud(a) {
    var cont = document.getElementById('amp-grafico');
    if (!cont) return;
    var botones = document.getElementById('amp-dias');
    var tiles = document.getElementById('amp-tiles');
    var lista = document.getElementById('amp-tramos');
    var lectura = document.getElementById('amp-lectura');
    var dias = diasConDatos(a), i, k;

    if (!dias.length) {
      botones.innerHTML = ''; tiles.innerHTML = ''; lista.innerHTML = ''; lectura.textContent = '';
      document.getElementById('amp-sub').textContent = '';
      cont.innerHTML = '<p class="chico">No hay datos de temperatura. Conectate a internet y volvé a abrir la app.</p>';
      return;
    }
    if (dias.indexOf(ampDia) < 0) ampDia = dias[0];

    var bh = '';
    for (i = 0; i < dias.length; i++) {
      bh += '<button type="button" class="dia-btn' + (dias[i] === ampDia ? ' activo' : '') + '" data-f="' + dias[i] +
            '" aria-pressed="' + (dias[i] === ampDia) + '">' + etiquetaBoton(dias[i], a.f) + '</button>';
    }
    botones.innerHTML = bh;
    document.getElementById('amp-sub').textContent = nombreDia(ampDia, a.f) + ' · ' + fechaLarga(ampDia);

    var filas = filasDelDia(ampDia), n = filas.length;
    var info = tramosDelDia(filas), tmin = filas[info.iMin], tmax = filas[info.iMax];
    var rMin = Math.round(tmin.t), rMax = Math.round(tmax.t), amplitud = rMax - rMin;

    tiles.innerHTML =
      '<div class="tile"><small>Mínima</small><b>' + rMin + '°</b><small>a las ' + dos(tmin.h) + ':00</small></div>' +
      '<div class="tile"><small>Máxima</small><b>' + rMax + '°</b><small>a las ' + dos(tmax.h) + ':00</small></div>' +
      '<div class="tile amp"><small>Amplitud</small><b>' + amplitud + '°</b><small>entre máx. y mín.</small></div>';

    // Escala del gráfico
    var W = 360, H = 232, ml = 34, mr = 14, mt = 28, mb = 28, pw = W - ml - mr, ph = H - mt - mb;
    var paso = pasoDeEscala(tmax.t - tmin.t + 2);
    var lo = Math.floor((tmin.t - 1) / paso) * paso, hi = Math.ceil((tmax.t + 1) / paso) * paso;
    function X(hf) { return ml + (hf / 23) * pw; }
    function Y(t) { return mt + (1 - (t - lo) / (hi - lo)) * ph; }
    function r1(x) { return Math.round(x * 10) / 10; }
    function ancla(x) { return x < ml + 64 ? 'start' : (x > ml + pw - 64 ? 'end' : 'middle'); }
    var halo = ' stroke="var(--tarjeta)" stroke-width="3" paint-order="stroke"';

    var s = '<svg id="amp-svg" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Gráfico de la temperatura hora por hora. ' +
            'Mínima ' + rMin + ' grados a las ' + dos(tmin.h) + ', máxima ' + rMax + ' grados a las ' + dos(tmax.h) +
            ', amplitud de ' + amplitud + ' grados.">';

    // Franjas de noche
    var so = solDe(ampDia);
    if (so) {
      var xa = X(Math.min(23, so.a / 60)), xt = X(Math.min(23, so.t / 60));
      s += '<rect x="' + ml + '" y="' + mt + '" width="' + r1(xa - ml) + '" height="' + ph + '" fill="currentColor" opacity=".08"/>';
      s += '<rect x="' + r1(xt) + '" y="' + mt + '" width="' + r1(ml + pw - xt) + '" height="' + ph + '" fill="currentColor" opacity=".08"/>';
    }
    // Cuadrícula y ejes
    for (var v = lo; v <= hi; v += paso) {
      s += '<line x1="' + ml + '" y1="' + r1(Y(v)) + '" x2="' + (ml + pw) + '" y2="' + r1(Y(v)) + '" stroke="var(--borde)" stroke-width="1"/>';
      s += '<text x="' + (ml - 6) + '" y="' + r1(Y(v) + 3.5) + '" text-anchor="end" font-size="10" fill="var(--suave)">' + v + '°</text>';
    }
    for (var hh = 0; hh <= 21; hh += 3) {
      s += '<text x="' + r1(X(hh)) + '" y="' + (H - 9) + '" text-anchor="middle" font-size="10" fill="var(--suave)">' + dos(hh) + ':00</text>';
    }
    // Líneas de la mínima y la máxima
    s += '<line x1="' + ml + '" y1="' + r1(Y(tmax.t)) + '" x2="' + (ml + pw) + '" y2="' + r1(Y(tmax.t)) + '" stroke="' + COLOR_SUBE + '" stroke-width="1" stroke-dasharray="4 4" opacity=".7"/>';
    s += '<line x1="' + ml + '" y1="' + r1(Y(tmin.t)) + '" x2="' + (ml + pw) + '" y2="' + r1(Y(tmin.t)) + '" stroke="' + COLOR_BAJA + '" stroke-width="1" stroke-dasharray="4 4" opacity=".7"/>';

    // La curva: cada tramo en un color según si sube (naranja) o baja (azul)
    var tr, pts, color, m, mx, my, sube;
    for (k = 0; k < info.tramos.length; k++) {
      tr = info.tramos[k]; pts = [];
      for (i = tr.i; i <= tr.j; i++) pts.push(r1(X(filas[i].h)) + ',' + r1(Y(filas[i].t)));
      color = tr.delta > 0 ? COLOR_SUBE : (tr.delta < 0 ? COLOR_BAJA : '#8a99a8');
      s += '<polyline points="' + pts.join(' ') + '" fill="none" stroke="' + color + '" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>';
    }
    // Cuánto sube o baja cada tramo, escrito sobre el gráfico (los cambios menores a 3° quedan solo en la lista)
    for (k = 0; k < info.tramos.length; k++) {
      tr = info.tramos[k];
      if (Math.abs(tr.delta) < 3) continue;
      m = Math.round((tr.i + tr.j) / 2); mx = X(filas[m].h); my = Y(filas[m].t); sube = tr.delta > 0;
      s += '<text x="' + r1(mx + (sube ? -8 : 8)) + '" y="' + r1(my - 3) + '" text-anchor="' + (sube ? 'end' : 'start') +
           '" font-size="12" font-weight="700" fill="' + (sube ? COLOR_SUBE : COLOR_BAJA) + '"' + halo + '>' +
           (sube ? '▲ ' : '▼ ') + Math.abs(tr.delta) + '°</text>';
    }
    // Mínima y máxima del día
    var xM = X(tmax.h), xm = X(tmin.h);
    s += '<circle cx="' + r1(xM) + '" cy="' + r1(Y(tmax.t)) + '" r="5" fill="' + COLOR_SUBE + '" stroke="var(--tarjeta)" stroke-width="2"/>';
    s += '<text x="' + r1(xM) + '" y="' + r1(Y(tmax.t) - 10) + '" text-anchor="' + ancla(xM) + '" font-size="11" font-weight="700" fill="var(--texto)"' + halo + '>máx ' + rMax + '° · ' + dos(tmax.h) + ':00</text>';
    s += '<circle cx="' + r1(xm) + '" cy="' + r1(Y(tmin.t)) + '" r="5" fill="' + COLOR_BAJA + '" stroke="var(--tarjeta)" stroke-width="2"/>';
    s += '<text x="' + r1(xm) + '" y="' + r1(Y(tmin.t) + 18) + '" text-anchor="' + ancla(xm) + '" font-size="11" font-weight="700" fill="var(--texto)"' + halo + '>mín ' + rMin + '° · ' + dos(tmin.h) + ':00</text>';

    // Marca de "ahora" (solo en el día de hoy)
    if (ampDia === a.f) {
      var hf = a.h + a.m / 60, tAhora = null, f0 = null, f1 = null;
      for (i = 0; i < n; i++) { if (filas[i].h === a.h) f0 = filas[i]; if (filas[i].h === a.h + 1) f1 = filas[i]; }
      if (f0) tAhora = f1 ? f0.t + (f1.t - f0.t) * a.m / 60 : f0.t;
      if (tAhora !== null) {
        var xn = X(hf);
        s += '<line x1="' + r1(xn) + '" y1="' + mt + '" x2="' + r1(xn) + '" y2="' + (mt + ph) + '" stroke="var(--acento)" stroke-width="1.5" stroke-dasharray="3 3"/>';
        s += '<circle cx="' + r1(xn) + '" cy="' + r1(Y(tAhora)) + '" r="4.5" fill="var(--acento)" stroke="var(--tarjeta)" stroke-width="2"/>';
        s += '<text x="' + r1(xn) + '" y="' + (mt - 8) + '" text-anchor="' + ancla(xn) + '" font-size="10.5" font-weight="700" fill="var(--acento)"' + halo + '>ahora ' + Math.round(tAhora) + '°</text>';
      }
    }
    // Zona táctil: al tocar o deslizar se ve la hora elegida
    s += '<line id="amp-cruz" x1="0" y1="' + mt + '" x2="0" y2="' + (mt + ph) + '" stroke="var(--texto)" stroke-width="1" opacity=".5" visibility="hidden"/>';
    s += '<circle id="amp-punto" r="4.5" fill="var(--tarjeta)" stroke="var(--texto)" stroke-width="2" visibility="hidden"/>';
    s += '<rect id="amp-zona" x="' + ml + '" y="' + mt + '" width="' + pw + '" height="' + ph + '" fill="transparent" style="touch-action: pan-y; cursor: crosshair"/>';
    s += '</svg>';
    cont.innerHTML = s;
    lectura.textContent = 'Tocá o deslizá el dedo por el gráfico para ver cada hora.';

    // Tramos en palabras
    var li = '';
    for (k = 0; k < info.tramos.length; k++) {
      tr = info.tramos[k];
      if (Math.abs(tr.delta) < 1) continue;
      sube = tr.delta > 0;
      li += '<li><span class="chip ' + (sube ? 'sube' : 'baja') + '">' + (sube ? '▲ Sube ' : '▼ Baja ') + Math.abs(tr.delta) + '°</span>' +
            '<span>de ' + dos(filas[tr.i].h) + ':00 (' + Math.round(filas[tr.i].t) + '°) a ' +
            dos(filas[tr.j].h) + ':00 (' + Math.round(filas[tr.j].t) + '°)</span></li>';
    }
    lista.innerHTML = li || '<li><span>La temperatura se mantiene estable durante el día.</span></li>';

    // Interacción con el gráfico
    var svg = document.getElementById('amp-svg'), zona = document.getElementById('amp-zona');
    var cruz = document.getElementById('amp-cruz'), punto = document.getElementById('amp-punto');
    function elegir(e) {
      var caja = svg.getBoundingClientRect();
      if (!caja.width) return;
      var hora = Math.round(((e.clientX - caja.left) / caja.width * W - ml) / pw * 23);
      hora = Math.max(0, Math.min(23, hora));
      var fila = null;
      for (var q = 0; q < n; q++) { if (filas[q].h === hora) { fila = filas[q]; break; } }
      if (!fila) return;
      var x = r1(X(hora));
      cruz.setAttribute('x1', x); cruz.setAttribute('x2', x); cruz.setAttribute('visibility', 'visible');
      punto.setAttribute('cx', x); punto.setAttribute('cy', r1(Y(fila.t))); punto.setAttribute('visibility', 'visible');
      var txt = dos(hora) + ':00 · ' + Math.round(fila.t) + '°';
      if (fila.s !== null) txt += ' · sensación ' + Math.round(fila.s) + '°';
      if (fila.hu !== null && fila.hu !== undefined) txt += ' · humedad ' + Math.round(fila.hu) + '%';
      lectura.textContent = txt;
    }
    function soltar(e) {
      ampInteractuando = false;
      if (e.type === 'pointerleave' && e.pointerType === 'mouse') {
        cruz.setAttribute('visibility', 'hidden'); punto.setAttribute('visibility', 'hidden');
      }
    }
    zona.addEventListener('pointerdown', function (e) { ampInteractuando = true; elegir(e); });
    zona.addEventListener('pointermove', elegir);
    zona.addEventListener('pointerup', soltar);
    zona.addEventListener('pointercancel', soltar);
    zona.addEventListener('pointerleave', soltar);
  }

  document.getElementById('amp-dias').addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('.dia-btn') : null;
    if (!b) return;
    ampDia = b.getAttribute('data-f');
    dibujarAmplitud(ahoraArgentina());
  });
  window.addEventListener('hashchange', function () {
    if (location.hash === '#amplitud') dibujarAmplitud(ahoraArgentina());   // al entrar, se actualiza la marca de "ahora"
  });

  // ---------------------------------------------------------------------------
  // Actualización: el fondo y la hora cada minuto; el resto cuando cambia la hora
  // ---------------------------------------------------------------------------
  var ultimaClave = '';
  function actualizar() {
    var a = ahoraArgentina();
    var fila = buscar(a.f, a.h);
    avisoViejo.hidden = principal.getAttribute('data-fecha') === a.f;
    aplicarTema(a, fila);
    document.getElementById('ahora-sub').textContent = 'Hora actual: ' + dos(a.h) + ':' + dos(a.m);

    var clave = a.f + 'T' + a.h;
    if (clave === ultimaClave) {         // la hora no cambió: solo se mueve la marca de "ahora" del gráfico
      if (location.hash === '#amplitud' && !ampInteractuando) dibujarAmplitud(a);
      return;
    }
    ultimaClave = clave;
    dibujarTabla(a);
    panelAhora(a, fila);
    recomendaciones(a, fila);
    if (!ampInteractuando) dibujarAmplitud(a);
  }
  actualizar();
  setInterval(actualizar, 60000);
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) actualizar();   // al volver a la app desde segundo plano
  });
})();
</script>
<script>
(function () {
  // Permite instalar la página como app y verla sin conexión
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('sw.js').catch(function () {});
    });
  }
  var pedido = null;
  var boton = document.getElementById('instalar');
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    pedido = e;
    boton.hidden = false;
  });
  boton.addEventListener('click', function () {
    if (!pedido) return;
    pedido.prompt();
    pedido.userChoice.then(function () { pedido = null; boton.hidden = true; });
  });
  window.addEventListener('appinstalled', function () { boton.hidden = true; });
})();
</script>
</body>
</html>
"""


def generar_html(dias, horas, sol, fecha_hoy, usados, ahora, ahora_dt):
    # Sección "Hoy": resumen del día + próximas 24 horas
    resumen = ""
    for d in dias:
        if d["fecha"] == fecha_hoy:
            resumen = tarjeta_hoy_html(d, sol[0] if sol else None)
            break
    hoy = resumen + horas_html(ventana_horas(horas, ahora_dt))
    if not hoy:
        hoy = '<p class="chico">No hay datos para hoy.</p>'

    creditos = ", ".join(CREDITOS.get(m, m) for m in usados)
    html = (PLANTILLA
            .replace("{{CANTIDAD}}", str(len(usados)))
            .replace("{{AHORA}}", ahora)
            .replace("{{FECHA}}", fecha_hoy)
            .replace("{{HOY}}", hoy)
            .replace("{{SEMANA}}", semana_html(dias, fecha_hoy, len(usados)))
            .replace("{{SOL}}", sol_html(sol))
            .replace("{{DATOS_HORAS}}", horas_json(horas))
            .replace("{{DATOS_SOL}}", sol_json(sol))
            .replace("{{CREDITOS}}", creditos))
    with open(ARCHIVO_HTML, "w", encoding="utf-8") as f:
        f.write(html)


# ----------------------------------------------------------------------------
# Programa principal
# ----------------------------------------------------------------------------

def main():
    ahora_dt = datetime.now(ZONA_ARG)
    ahora = ahora_dt.strftime("%Y-%m-%d %H:%M")
    fecha_hoy = ahora_dt.strftime("%Y-%m-%d")
    print(f"Descargando pronósticos para San Francisco, Córdoba ({ahora})...\n")
    diarios, horarios = descargar_todo()

    if not diarios:
        print("\nNo se pudo descargar ningún modelo. Revisá tu conexión a internet y probá de nuevo.")
        return

    guardar_csv(diarios, horarios, ahora)
    dias, usados = calcular_promedios(diarios)

    if not dias:
        print("\nNo hubo datos suficientes de los modelos elegidos para armar la página.")
        return

    horas = calcular_horas(horarios, usados, fecha_hoy)
    sol = calcular_sol_dias(fecha_hoy, DIAS_PRONOSTICO)

    # Resumen diario en pantalla
    print(f"\nPromedio de {len(usados)} modelos: {', '.join(usados)}\n")
    print(f"{'Fecha':<12}{'Máx °C':>8}{'Mín °C':>8}{'Lluvia mm':>11}{'Prob.':>7}"
          f"{'UV máx':>8}{'Viento':>8}   Modelos")
    print("-" * 75)
    for d in dias:
        uv = "-" if d["uv_max"] is None else num(d["uv_max"])
        viento = "-" if d["viento_max"] is None else num(d["viento_max"])
        print(f"{d['fecha']:<12}{num(d['tmax'], 1):>8}{num(d['tmin'], 1):>8}"
              f"{num(d['lluvia'], 1):>11}{str(d['prob']) + '%':>7}{uv:>8}{viento:>8}   {d['modelos_total']}")
    print("(Viento: máximo del día en km/h)")

    print(f"\nHoy: amanecer {sol[0]['amanecer']} · atardecer {sol[0]['atardecer']} "
          f"(el día dura {sol[0]['duracion']})")

    # Próximas 24 horas, en pantalla
    ventana = ventana_horas(horas, ahora_dt)
    if ventana:
        print(f"\nPróximas 24 horas (desde las {ahora_dt.hour:02d}:00):\n")
        print(f"{'Día y hora':<13}{'Temp °C':>9}{'Sens. °C':>10}{'Prob. lluvia':>14}{'Lluvia mm':>11}"
              f"{'UV':>5}{'Viento':>8}")
        print("-" * 70)
        for h in ventana:
            sens = "-" if h["sens"] is None else num(h["sens"], 1)
            uv = "-" if h["uv"] is None else num(h["uv"])
            viento = "-" if h["viento"] is None else num(h["viento"])
            dia_hora = f"{h['fecha'][8:10]}/{h['fecha'][5:7]} {h['hora']:02d}:00"
            print(f"{dia_hora:<13}{num(h['temp'], 1):>9}{sens:>10}{str(h['prob']) + '%':>14}"
                  f"{num(h['lluvia_mm'], 1):>11}{uv:>5}{viento:>8}")
    else:
        print("\nNo hubo datos por hora para las próximas horas.")

    generar_html(dias, horas, sol, fecha_hoy, usados, ahora, ahora_dt)
    print(f"\nHistoriales guardados en:\n{ARCHIVO_CSV}\n{ARCHIVO_CSV_HORARIO}")
    print(f"\nPágina creada. Abrila con doble clic en:\n{ARCHIVO_HTML}")
    print("\nDatos: Open-Meteo.com (CC BY 4.0)")


if __name__ == "__main__":
    main()

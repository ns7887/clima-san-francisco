"""
Pronóstico para San Francisco (Córdoba): promedio de varios modelos.

Qué hace:
  1. Le pide a Open-Meteo el pronóstico de 8 días (hoy + los 7 siguientes),
     diario y por hora, de 6 modelos.
  2. Guarda TODOS los modelos en "historial_pronosticos.csv" (diario) y
     "historial_horario.csv" (por hora, primeros 3 días), para medir más
     adelante cuál acierta más en la ciudad.
  3. Calcula el promedio de los modelos elegidos en USAR_EN_PROMEDIO.
  4. Calcula la hora exacta de amanecer y atardecer para la ciudad.
  5. Crea "index.html": la página con un menú lateral con tres secciones:
     Hoy (próximas 24 horas), Semana (próximos 7 días) y Amanecer/atardecer.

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


# ----------------------------------------------------------------------------
# Descarga de datos
# ----------------------------------------------------------------------------

def pedir_pronostico(codigo_modelo, con_sensacion=True):
    """Pide a Open-Meteo el pronóstico diario y por hora de un modelo."""
    diario = "temperature_2m_max,temperature_2m_min,precipitation_sum"
    por_hora = "temperature_2m,precipitation"
    if con_sensacion:
        diario += ",apparent_temperature_max,apparent_temperature_min"
        por_hora += ",apparent_temperature"
    parametros = {
        "latitude": LATITUD,
        "longitude": LONGITUD,
        "daily": diario,
        "hourly": por_hora,
        "timezone": "America/Argentina/Cordoba",
        "forecast_days": DIAS_PRONOSTICO,
        "models": codigo_modelo,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode(parametros)
    with urlopen(url, timeout=30) as respuesta:
        return json.load(respuesta)


def pedir_con_respaldo(codigo_modelo):
    """Si un modelo no acepta la sensación térmica, se lo pide sin ella."""
    try:
        return pedir_pronostico(codigo_modelo, con_sensacion=True)
    except HTTPError as e:
        if e.code == 400:
            return pedir_pronostico(codigo_modelo, con_sensacion=False)
        raise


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


def valores_por_fecha(d):
    """Convierte los datos diarios de un modelo en {fecha: (tmax, tmin, lluvia, smax, smin)}."""
    return {
        fecha: (tmax, tmin, lluvia, smax, smin)
        for fecha, tmax, tmin, lluvia, smax, smin in zip(
            d["time"], d["temperature_2m_max"], d["temperature_2m_min"],
            d["precipitation_sum"],
            _lista(d, "apparent_temperature_max"),
            _lista(d, "apparent_temperature_min"))
    }


def calcular_promedios(diarios):
    """Promedio por día de los modelos elegidos (ignora los que no tienen dato)."""
    usados = [m for m in USAR_EN_PROMEDIO if m in diarios]
    por_modelo = {m: valores_por_fecha(diarios[m]) for m in usados}
    fechas = sorted({f for datos in por_modelo.values() for f in datos})

    dias = []
    for fecha in fechas:
        tmaxs, tmins, lluvias, smaxs, smins = [], [], [], [], []
        for datos in por_modelo.values():
            tmax, tmin, lluvia, smax, smin = datos.get(fecha, (None,) * 5)
            if tmax is not None:
                tmaxs.append(tmax)
            if tmin is not None:
                tmins.append(tmin)
            if lluvia is not None:
                lluvias.append(lluvia)
            if smax is not None:
                smaxs.append(smax)
            if smin is not None:
                smins.append(smin)
        if not tmaxs or not tmins:
            continue  # ningún modelo tiene datos para ese día

        con_lluvia = sum(1 for x in lluvias if x >= UMBRAL_LLUVIA_DIA_MM)
        dias.append({
            "fecha": fecha,
            "tmax": mean(tmaxs),
            "tmin": mean(tmins),
            "sens_max": promedio_o_none(smaxs),
            "sens_min": promedio_o_none(smins),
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


def calcular_horas(horarios, usados, fecha_texto, cantidad=96):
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
        por_modelo[m] = {
            hora: (t, ll, sens)
            for hora, t, ll, sens in zip(
                h["time"], h["temperature_2m"], h["precipitation"],
                _lista(h, "apparent_temperature"))
        }

    inicio = datetime.strptime(fecha_texto, "%Y-%m-%d")
    horas = []
    for k in range(cantidad):
        momento = inicio + timedelta(hours=k)
        clave = momento.strftime("%Y-%m-%dT%H:00")
        temps, lluvias, sensaciones = [], [], []
        for datos in por_modelo.values():
            t, ll, sens = datos.get(clave, (None, None, None))
            if t is not None:
                temps.append(t)
            if ll is not None:
                lluvias.append(ll)
            if sens is not None:
                sensaciones.append(sens)
        if not temps:
            continue
        con_lluvia = sum(1 for x in lluvias if x >= UMBRAL_LLUVIA_HORA_MM)
        horas.append({
            "fecha": momento.strftime("%Y-%m-%d"),
            "hora": momento.hour,
            "temp": mean(temps),
            "sens": promedio_o_none(sensaciones),
            "lluvia_mm": mean(lluvias) if lluvias else 0.0,
            "prob": round(100 * con_lluvia / len(lluvias)) if lluvias else 0,
        })
    return horas


def ventana_horas(horas, ahora_dt, cantidad=24):
    """Las 'cantidad' horas que empiezan en la hora que está transcurriendo."""
    actual = (ahora_dt.strftime("%Y-%m-%d"), ahora_dt.hour)
    return [h for h in horas if (h["fecha"], h["hora"]) >= actual][:cantidad]


def horas_json(horas):
    """Todas las horas, en formato compacto, para que la página elija las 24 que corresponden."""
    filas = [{"f": h["fecha"], "h": h["hora"], "t": round(h["temp"], 1),
              "s": None if h["sens"] is None else round(h["sens"], 1),
              "p": h["prob"], "mm": round(h["lluvia_mm"], 2)} for h in horas]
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
        })
    return lista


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


def tarjeta_hoy_html(d, sol_hoy):
    """Resumen del día de hoy: máxima, mínima, sensación térmica, lluvia y sol."""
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

    sol = ""
    if sol_hoy:
        sol = (f'<p class="sens">🌅 Amanecer {sol_hoy["amanecer"]} · '
               f'🌇 Atardecer {sol_hoy["atardecer"]}</p>')

    return f"""
    <article class="tarjeta">
      <div class="cabecera">
        <div><h2>{dia}</h2><p class="fecha">{fecha}</p></div>
        <div class="icono" aria-hidden="true">{icono(d["lluvia"])}</div>
      </div>
      <p class="temps"><span class="max">{num(d["tmax"])}°</span>
         <span class="min">mín {num(d["tmin"])}°</span></p>
      {sens}
      {sol}
      <p class="rango">Máxima entre {num(tmax_min)}° y {num(tmax_max)}° según el modelo</p>
      <p class="lluvia">{lluvia}</p>
      {aviso_discrepancia(d)}
    </article>"""


def dia_relativo(fecha_texto):
    """'de hoy', 'de mañana' o 'del sábado' (para decir hasta cuándo llega la tabla)."""
    dia, _ = etiqueta_fecha(fecha_texto)
    if dia == "Hoy":
        return "de hoy"
    if dia == "Mañana":
        return "de mañana"
    return "del " + dia.lower()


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
    """Máxima, mínima y probabilidad de lluvia de cada uno de los 7 días siguientes."""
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
      <div class="prob-fila"><span>Probabilidad de lluvia</span><strong>{d["prob"]}%</strong></div>
      <div class="barra"><i style="width:{d["prob"]}%"></i></div>
      <p class="chico detalle">{detalle}</p>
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
    --barra-fondo: #e3eaf2; --ahora: #e8f1ff; --menu-ancho: 280px;
    color-scheme: light dark;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --fondo: #0f1620; --tarjeta: #18222e; --texto: #e8eef4; --suave: #9fb0c0;
      --acento: #6aa5ff; --aviso-fondo: #3a2f10; --aviso-texto: #ffd982; --borde: #2a3746;
      --barra-fondo: #263445; --ahora: #1d3250;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         background: var(--fondo); color: var(--texto); line-height: 1.4; }
  main { max-width: 640px; margin: 0 auto; padding: 16px 16px 40px; }
  h1 { font-size: 1.4rem; margin: 8px 0 4px; }
  .sub { color: var(--suave); margin: 0 0 16px; font-size: .95rem; }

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
  .aviso { margin: 12px 0 0; padding: 8px 12px; border-radius: 10px;
           background: var(--aviso-fondo); color: var(--aviso-texto); font-size: .9rem; }
  .prob-fila { display: flex; justify-content: space-between; margin: 10px 0 6px; }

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
  .pie { color: var(--suave); font-size: .82rem; margin-top: 24px; }
  .pie a { color: var(--acento); }
  .pie p { margin: 0 0 10px; }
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
  <a href="#sol" data-seccion="sol">🌅 Amanecer / atardecer</a>
</nav>
<main data-fecha="{{FECHA}}">
  <h1>Clima en San Francisco, Córdoba</h1>
  <p class="sub">Promedio de {{CANTIDAD}} modelos meteorológicos · Actualizado {{AHORA}}</p>
  <p class="aviso" id="aviso-viejo" hidden>⚠️ Estos datos son de un día anterior.
     Conectate a internet y volvé a abrir la app para ver el pronóstico de hoy.</p>
  <button id="instalar" class="instalar" hidden>📲 Instalar la app en tu celular</button>

  <div id="vista-hoy" class="vista activa">
    {{HOY}}
  </div>

  <div id="vista-semana" class="vista">
    <h2 class="titulo-vista">Los próximos 7 días</h2>
    {{SEMANA}}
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
<script>
(function () {
  // Menú lateral y secciones (Hoy, Semana, Amanecer / atardecer)
  var vistas = ['hoy', 'semana', 'sol'];
  var nombres = { hoy: 'Hoy', semana: 'Semana', sol: 'Amanecer / atardecer' };
  var menu = document.getElementById('menu');
  var fondo = document.getElementById('fondo-menu');
  var boton = document.getElementById('menu-btn');
  var titulo = document.getElementById('titulo-sup');

  function cerrar() {
    menu.classList.remove('abierto');
    fondo.hidden = true;
    boton.setAttribute('aria-expanded', 'false');
  }
  function abrir() {
    menu.classList.add('abierto');
    fondo.hidden = false;
    boton.setAttribute('aria-expanded', 'true');
  }
  boton.addEventListener('click', function () {
    if (menu.classList.contains('abierto')) cerrar(); else abrir();
  });
  fondo.addEventListener('click', cerrar);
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

  // Próximas 24 horas, empezando por la hora que está transcurriendo.
  // Se usa siempre la hora de Argentina (UTC-3, sin horario de verano),
  // aunque el celular esté configurado en otra zona.
  var DIAS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
  var MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
               'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
  var principal = document.querySelector('main');
  var contenedor = document.getElementById('horas-filas');
  var subtitulo = document.getElementById('horas-sub');
  var avisoViejo = document.getElementById('aviso-viejo');
  var datos = [];
  try { datos = JSON.parse(document.getElementById('datos-horas').textContent); } catch (e) { datos = []; }
  var ultimaClave = '';

  function dos(n) { return (n < 10 ? '0' : '') + n; }
  function fechaTexto(d) { return d.getUTCFullYear() + '-' + dos(d.getUTCMonth() + 1) + '-' + dos(d.getUTCDate()); }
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

  function dibujar() {
    if (!contenedor) return;
    var ahora = new Date(Date.now() - 3 * 3600 * 1000);
    var hoy = fechaTexto(ahora);
    var hora = ahora.getUTCHours();

    // Aviso si los datos son de un día anterior
    avisoViejo.hidden = principal.getAttribute('data-fecha') === hoy;

    var clave = hoy + 'T' + hora;
    if (clave === ultimaClave) return;   // la hora no cambió: no hay nada que redibujar
    ultimaClave = clave;

    var ventana = datos.filter(function (d) {
      return d.f > hoy || (d.f === hoy && d.h >= hora);
    }).slice(0, 24);

    if (!ventana.length) {
      contenedor.innerHTML = '<p class="chico">No hay datos para las próximas horas. ' +
                             'Conectate a internet y volvé a abrir la app.</p>';
      subtitulo.textContent = '';
      return;
    }

    var html = '';
    var anterior = null;
    for (var i = 0; i < ventana.length; i++) {
      var d = ventana[i];
      if (anterior !== null && d.f !== anterior) {
        html += '<div class="fila-dia">' + nombreDia(d.f, hoy) + ' · ' + fechaLarga(d.f) + '</div>';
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
    var primero = ventana[0];
    var ultimo = ventana[ventana.length - 1];
    subtitulo.textContent = 'Desde las ' + dos(primero.h) + ':00 ' + relativo(primero.f, hoy) +
                            ' hasta las ' + dos(ultimo.h) + ':00 ' + relativo(ultimo.f, hoy);
  }

  dibujar();
  setInterval(dibujar, 60000);   // se actualiza solo cuando cambia la hora
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) dibujar();   // al volver a la app desde segundo plano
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
    # Sección "Hoy": resumen del día + hora por hora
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
    print(f"{'Fecha':<12}{'Máx °C':>8}{'Mín °C':>8}{'Lluvia mm':>11}{'Prob.':>7}   Modelos")
    print("-" * 59)
    for d in dias:
        print(f"{d['fecha']:<12}{num(d['tmax'], 1):>8}{num(d['tmin'], 1):>8}"
              f"{num(d['lluvia'], 1):>11}{str(d['prob']) + '%':>7}   {d['modelos_total']}")

    print(f"\nHoy: amanecer {sol[0]['amanecer']} · atardecer {sol[0]['atardecer']} "
          f"(el día dura {sol[0]['duracion']})")

    # Próximas 24 horas, en pantalla
    ventana = ventana_horas(horas, ahora_dt)
    if ventana:
        print(f"\nPróximas 24 horas (desde las {ahora_dt.hour:02d}:00):\n")
        print(f"{'Día y hora':<13}{'Temp °C':>9}{'Sens. °C':>10}{'Prob. lluvia':>14}{'Lluvia mm':>11}")
        print("-" * 57)
        for h in ventana:
            sens = "-" if h["sens"] is None else num(h["sens"], 1)
            dia_hora = f"{h['fecha'][8:10]}/{h['fecha'][5:7]} {h['hora']:02d}:00"
            print(f"{dia_hora:<13}{num(h['temp'], 1):>9}{sens:>10}{str(h['prob']) + '%':>14}"
                  f"{num(h['lluvia_mm'], 1):>11}")
    else:
        print("\nNo hubo datos por hora para las próximas horas.")

    generar_html(dias, horas, sol, fecha_hoy, usados, ahora, ahora_dt)
    print(f"\nHistoriales guardados en:\n{ARCHIVO_CSV}\n{ARCHIVO_CSV_HORARIO}")
    print(f"\nPágina creada. Abrila con doble clic en:\n{ARCHIVO_HTML}")
    print("\nDatos: Open-Meteo.com (CC BY 4.0)")


if __name__ == "__main__":
    main()

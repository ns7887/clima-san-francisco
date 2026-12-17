"""
Pronóstico para San Francisco (Córdoba): promedio de varios modelos.

Qué hace:
  1. Le pide a Open-Meteo el pronóstico de 5 días (diario y por hora) de 6 modelos.
  2. Guarda TODOS los modelos en "historial_pronosticos.csv" (diario) y
     "historial_horario.csv" (por hora), para medir más adelante cuál
     acierta más en la ciudad.
  3. Calcula el promedio de los modelos elegidos en USAR_EN_PROMEDIO.
  4. Crea "index.html": la página con el pronóstico hora por hora de hoy
     y el resumen de los próximos días. Se abre con doble clic.

Datos: Open-Meteo.com (licencia CC BY 4.0). Uso gratuito no comercial.
No necesita instalar nada extra, solo Python.
"""

import csv
import json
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
ZONA_ARG = timezone(timedelta(hours=-3))

CARPETA = os.path.dirname(os.path.abspath(__file__))
ARCHIVO_CSV = os.path.join(CARPETA, "historial_pronosticos.csv")
ARCHIVO_CSV_HORARIO = os.path.join(CARPETA, "historial_horario.csv")
ARCHIVO_HTML = os.path.join(CARPETA, "index.html")

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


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
        "forecast_days": 5,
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
            for j, hora in enumerate(h["time"]):
                escritor.writerow([ahora, nombre, hora,
                                   h["temperature_2m"][j], h["precipitation"][j]])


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

        dias.append({
            "fecha": fecha,
            "tmax": mean(tmaxs),
            "tmin": mean(tmins),
            "sens_max": promedio_o_none(smaxs),
            "sens_min": promedio_o_none(smins),
            "tmax_rango": (min(tmaxs), max(tmaxs)),
            "lluvia": mean(lluvias) if lluvias else 0.0,
            "lluvia_rango": (min(lluvias), max(lluvias)) if lluvias else (0.0, 0.0),
            "modelos_con_lluvia": sum(1 for x in lluvias if x >= UMBRAL_LLUVIA_DIA_MM),
            "modelos_total": len(tmaxs),
            "discrepan": bool(
                (max(tmaxs) - min(tmaxs) >= DISCREPANCIA_TEMP_C)
                or (lluvias and max(lluvias) - min(lluvias) >= DISCREPANCIA_LLUVIA_MM)
            ),
        })
    return dias, usados


def calcular_horas(horarios, usados, fecha_texto):
    """
    Promedio hora por hora de un día (formato 'AAAA-MM-DD').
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

    horas = []
    for hh in range(24):
        clave = f"{fecha_texto}T{hh:02d}:00"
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
            "hora": hh,
            "temp": mean(temps),
            "sens": promedio_o_none(sensaciones),
            "lluvia_mm": mean(lluvias) if lluvias else 0.0,
            "prob": round(100 * con_lluvia / len(lluvias)) if lluvias else 0,
        })
    return horas


def num(x, decimales=0):
    """Formatea un número con coma decimal (estilo argentino)."""
    return f"{x:.{decimales}f}".replace(".", ",")


def etiqueta_fecha(fecha_texto):
    f = datetime.strptime(fecha_texto, "%Y-%m-%d")
    es_hoy = f.date() == datetime.now(ZONA_ARG).date()
    dia = "Hoy" if es_hoy else DIAS[f.weekday()].capitalize()
    return dia, f"{f.day} de {MESES[f.month - 1]}"


def icono(lluvia_mm):
    if lluvia_mm < 1:
        return "☀️"
    if lluvia_mm < 10:
        return "🌦️"
    return "🌧️"


def tarjeta_html(d):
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

    aviso = ""
    if d["discrepan"]:
        aviso = ('<p class="aviso">⚠️ Los modelos discrepan bastante este día: '
                 'tomá el pronóstico con cautela.</p>')

    return f"""
    <article class="tarjeta">
      <div class="cabecera">
        <div><h2>{dia}</h2><p class="fecha">{fecha}</p></div>
        <div class="icono" aria-hidden="true">{icono(d["lluvia"])}</div>
      </div>
      <p class="temps"><span class="max">{num(d["tmax"])}°</span>
         <span class="min">mín {num(d["tmin"])}°</span></p>
      {sens}
      <p class="rango">Máxima entre {num(tmax_min)}° y {num(tmax_max)}° según el modelo</p>
      <p class="lluvia">{lluvia}</p>
      {aviso}
    </article>"""


def horas_html(horas, fecha_texto):
    """Sección con la temperatura y la probabilidad de lluvia de cada hora de hoy."""
    if not horas:
        return ""
    f = datetime.strptime(fecha_texto, "%Y-%m-%d")
    titulo = f"{DIAS[f.weekday()]} {f.day} de {MESES[f.month - 1]}"
    filas = []
    for h in horas:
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
    <section class="tarjeta" id="horas" data-fecha="{fecha_texto}">
      <h2>Hoy, hora por hora</h2>
      <p class="fecha">{titulo}</p>
      <p class="aviso" id="aviso-horas" hidden>⚠️ Estos datos son de otro día.
         Volvé a ejecutar el programa para ver el pronóstico de hoy.</p>
      <div class="fila encabezado">
        <span class="h">Hora</span><span class="t">Temp.</span><span class="s">Sens.</span>
        <span class="barra-titulo">Prob. de lluvia</span>
        <span class="p"></span><span class="mm">Lluvia</span>
      </div>
      {"".join(filas)}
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
<style>
  :root {
    --fondo: #f3f6fa; --tarjeta: #ffffff; --texto: #1b2733; --suave: #5b6b7a;
    --acento: #1f6feb; --aviso-fondo: #fff4d6; --aviso-texto: #6b4b00; --borde: #dde4ec;
    --barra-fondo: #e3eaf2; --ahora: #e8f1ff;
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
  main { max-width: 640px; margin: 0 auto; padding: 20px 16px 40px; }
  h1 { font-size: 1.4rem; margin: 8px 0 4px; }
  .sub { color: var(--suave); margin: 0 0 20px; font-size: .95rem; }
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
  .aviso { margin: 12px 0 0; padding: 8px 12px; border-radius: 10px;
           background: var(--aviso-fondo); color: var(--aviso-texto); font-size: .9rem; }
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
  .fila.pasada { opacity: .45; }
  .fila.ahora { background: var(--ahora); font-weight: 600; }
  .fila.ahora .h::after { content: " · ahora"; font-size: .7rem; color: var(--acento); }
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
<main>
  <h1>Clima en San Francisco, Córdoba</h1>
  <p class="sub">Promedio de {{CANTIDAD}} modelos meteorológicos · Actualizado {{AHORA}}</p>
  <button id="instalar" class="instalar" hidden>📲 Instalar la app en tu celular</button>
  {{HORAS}}
  {{TARJETAS}}
  <footer class="pie">
    <p><strong>Cómo se calcula:</strong> promediamos los pronósticos de modelos de
       instituciones meteorológicas de todo el mundo. Es un pronóstico automático
       y no oficial. Todavía no medimos cuál de ellos acierta más en San Francisco,
       por eso por ahora todos pesan igual.</p>
    <p><strong>Probabilidad de lluvia:</strong> es el porcentaje de modelos que prevén
       lluvia en esa hora. Si los {{CANTIDAD}} modelos coinciden, marca 100%; es una guía
       del grado de acuerdo entre ellos, no una probabilidad estadística exacta.</p>
    <p><strong>Sensación térmica:</strong> cómo se siente la temperatura teniendo en cuenta
       humedad, viento y sol, según el cálculo de Open-Meteo. Es un promedio de los
       modelos, igual que la temperatura.</p>
    <p><strong>Alertas oficiales:</strong> ante tormentas fuertes, granizo o vientos,
       consultá siempre al <a href="https://www.smn.gob.ar">Servicio Meteorológico Nacional</a>.</p>
    <p><strong>Créditos:</strong> modelos de {{CREDITOS}}.
       Datos obtenidos a través de <a href="https://open-meteo.com">Open-Meteo.com</a>
       (licencia CC BY 4.0).</p>
  </footer>
</main>
<script>
(function () {
  var s = document.getElementById('horas');
  if (!s) return;
  var d = new Date();
  var hoy = d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2);
  if (s.getAttribute('data-fecha') !== hoy) {
    document.getElementById('aviso-horas').hidden = false;
    return;
  }
  var h = d.getHours();
  var filas = s.querySelectorAll('.fila[data-hora]');
  for (var i = 0; i < filas.length; i++) {
    var x = parseInt(filas[i].getAttribute('data-hora'), 10);
    if (x < h) filas[i].classList.add('pasada');
    else if (x === h) filas[i].classList.add('ahora');
  }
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


def generar_html(dias, horas, fecha_hoy, usados, ahora):
    tarjetas = "\n".join(tarjeta_html(d) for d in dias)
    creditos = ", ".join(CREDITOS.get(m, m) for m in usados)
    html = (PLANTILLA
            .replace("{{CANTIDAD}}", str(len(usados)))
            .replace("{{AHORA}}", ahora)
            .replace("{{HORAS}}", horas_html(horas, fecha_hoy))
            .replace("{{TARJETAS}}", tarjetas)
            .replace("{{CREDITOS}}", creditos))
    with open(ARCHIVO_HTML, "w", encoding="utf-8") as f:
        f.write(html)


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

    # Resumen diario en pantalla
    print(f"\nPromedio de {len(usados)} modelos: {', '.join(usados)}\n")
    print(f"{'Fecha':<12}{'Máx °C':>8}{'Mín °C':>8}{'Lluvia mm':>11}   Modelos")
    print("-" * 52)
    for d in dias:
        print(f"{d['fecha']:<12}{num(d['tmax'], 1):>8}{num(d['tmin'], 1):>8}"
              f"{num(d['lluvia'], 1):>11}   {d['modelos_total']}")

    # Hoy, hora por hora, en pantalla
    if horas:
        print(f"\nHoy ({fecha_hoy}), hora por hora:\n")
        print(f"{'Hora':<8}{'Temp °C':>9}{'Sens. °C':>10}{'Prob. lluvia':>14}{'Lluvia mm':>11}")
        print("-" * 52)
        for h in horas:
            sens = "-" if h["sens"] is None else num(h["sens"], 1)
            print(f"{h['hora']:02d}:00   {num(h['temp'], 1):>8}{sens:>10}{str(h['prob']) + '%':>14}"
                  f"{num(h['lluvia_mm'], 1):>11}")
    else:
        print("\nNo hubo datos por hora para hoy.")

    generar_html(dias, horas, fecha_hoy, usados, ahora)
    print(f"\nHistoriales guardados en:\n{ARCHIVO_CSV}\n{ARCHIVO_CSV_HORARIO}")
    print(f"\nPágina creada. Abrila con doble clic en:\n{ARCHIVO_HTML}")
    print("\nDatos: Open-Meteo.com (CC BY 4.0)")


if __name__ == "__main__":
    main()

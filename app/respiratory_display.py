"""SVC/MVV display coordinates: expiration up, inspiration down.

MiniSpir's native volumes use the opposite sign. Project only the drawing;
device samples, stored curves and numerical results retain their native values.
"""


# Función: Elige el signo visual para que la inspiración baje y la espiración suba, sin cambiar los
#     datos almacenados.
# Parámetros:
#   driver_id: Identificador interno del controlador del espirómetro.
# Devuelve: -1 para MiniSpir/volúmenes Winspiro, +1 para otros controladores.
def volume_sign(driver_id):
    return -1 if driver_id in ('mir-minispir-ii','mir-spirobank-ii','winspiro-volume') else 1


# Función: Proyecta únicamente el signo del volumen de una curva SVC/MVV para su presentación.
# Parámetros:
#   curve: Secuencia de tripletas (tiempo, volumen, flujo) en coordenadas nativas.
#   driver_id: Identificador interno del controlador del espirómetro.
# Devuelve: Nueva lista (tiempo s, volumen L con signo visual, flujo original).
def volume_time_curve(curve, driver_id):
    sign=volume_sign(driver_id)
    return [(t,sign*volume,flow) for t,volume,flow in curve]


# Función: Deriva diferencias de volumen/tiempo para la guía de respiración; nunca se usa como
#     medición clínica.
# Parámetros:
#   curve: Curva nativa (t, v, f); el flujo aproximado permite contar respiraciones cuando no hay
#     canal de flujo.
#   driver_id: Identificador interno del controlador del espirómetro.
# Devuelve: Lista (tiempo s, volumen visual L, flujo aproximado L/s); primer flujo cero.
def volume_guidance_curve(curve,driver_id):
    """Volume differences for breathing guidance only, never clinical results.

    MIR VT points have no measured flow channel. Derive signs from their
    recorded volume/time solely to count preparation breaths on screen.
    """
    displayed=volume_time_curve(curve,driver_id)
    result=[]
    for i,(time,volume,_) in enumerate(displayed):
        flow=(volume-displayed[i-1][1])/(time-displayed[i-1][0]) if i and time>displayed[i-1][0] else 0.
        result.append((time,volume,flow))
    return result

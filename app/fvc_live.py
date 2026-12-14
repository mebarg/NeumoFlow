"""Provisional FVC capture cues from the signed CPFS acquisition curve."""
from bisect import bisect_right
import math


def capture_cue(curve):
    """Devuelve el mensaje en vivo para la espiración con el mayor flujo positivo.

    curve contiene puntos (tiempo en s, volumen en L, flujo en L/s).
    El reloj parte del T0 extrapolado. Los umbrales de 0,3 L/s de pico y 0,1 L
    de excursión reducen avisos por ruido en reposo. El mensaje es orientativo.
    """
    if len(curve) < 2 or any(not all(math.isfinite(x) for x in p) for p in curve):
        return 'Capturando'
    times=[p[0] for p in curve]
    if any(b <= a for a,b in zip(times,times[1:])):
        return 'Capturando'
    peak=max(range(len(curve)),key=lambda i:curve[i][2])
    if curve[peak][2] < .3:
        return 'Capturando'
    start=peak
    while start > 0 and curve[start-1][2] > 0:
        start-=1
    # The explicit origin/boundary point precedes the first flow interval.
    start=max(0,start-1)
    if any(p[2] < 0 for p in curve[peak:]):
        return 'Capturando'
    # Same tangent/mid-interval convention as the final CPFS metrics. Preview
    # points contain cumulative volume at interval ends plus an explicit origin.
    origin=curve[start][1]
    if peak > 0:
        t_peak=(times[peak-1]+times[peak])/2
        v_peak=(curve[peak-1][1]+curve[peak][1])/2-origin
        t_zero=t_peak-v_peak/curve[peak][2]
    else:
        t_zero=times[start]
    elapsed=times[-1]-t_zero
    excursion=curve[-1][1]-curve[start][1]
    if elapsed >= 1.-1e-9 and excursion >= .1:
        target=times[-1]-1.
        i=max(0,min(len(curve)-2,bisect_right(times,target)-1))
        a,b=curve[i],curve[i+1]
        volume=a[1]+(b[1]-a[1])*(target-a[0])/(b[0]-a[0])
        volumes=[volume,*[p[1] for p in curve[i+1:]]]
        if max(volumes)-min(volumes) <= .025+1e-9:
            return 'Meseta detectada · revisá la curva'
    if elapsed >= 15.-1e-9 and excursion >= .1:
        return '15 s de espiración · criterio de fin alcanzado'
    if elapsed >= 6.-1e-9:
        return '6 s de espiración · seguí hasta meseta'
    return 'Capturando'

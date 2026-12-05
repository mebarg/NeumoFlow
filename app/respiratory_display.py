"""SVC/MVV display coordinates: expiration up, inspiration down.

MiniSpir's native volumes use the opposite sign. Project only the drawing;
device samples, stored curves and numerical results retain their native values.
"""


def volume_sign(driver_id):
    return -1 if driver_id in ('mir-minispir-ii','winspiro-volume') else 1


def volume_time_curve(curve, driver_id):
    sign=volume_sign(driver_id)
    return [(t,sign*volume,flow) for t,volume,flow in curve]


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

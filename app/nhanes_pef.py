"""NHANES III PEF, Hankinson et al. AJRCCM 1999;159:179–187, Tables 4–5.

Age in years, standing height in cm, PEF in L/s. Group selection is explicit;
unknown or unsupported ethnicity never falls back to another population.
"""
import math

EQUATION='nhanes3-pef1999-v1'
# (intercept, age, age², height² for predicted, height² for LIN).
COEFFICIENTS={
    ('M','caucasian',False):(-.5962,-.12357,.013135,.00024962,.00017635),
    ('M','caucasian',True):(1.0523,.08272,-.001301,.00024962,.00017635),
    ('M','african_american',False):(-.2684,-.28016,.018202,.00027333,.00018938),
    ('M','african_american',True):(2.2257,-.04082,0.,.00027333,.00018938),
    ('M','mexican_american',False):(-.9537,-.19602,.014497,.00030243,.00021833),
    ('M','mexican_american',True):(.087,.06580,-.001195,.00030243,.00021833),
    ('F','caucasian',False):(-3.6181,.60644,-.016846,.00018623,.00012148),
    ('F','caucasian',True):(.9267,.06929,-.001031,.00018623,.00012148),
    ('F','african_american',False):(-1.2398,.16375,0.,.00019746,.00012160),
    ('F','african_american',True):(1.3597,.03458,-.000847,.00019746,.00012160),
    ('F','mexican_american',False):(-3.2549,.47495,-.013193,.00022203,.00014611),
    ('F','mexican_american',True):(.2401,.06174,-.001023,.00022203,.00014611),
}


# Función: Aplica los coeficientes NHANES III de PEF al tramo etario y grupo declarado, sin
#     sustituciones de etnia.
# Parámetros:
#   sex: Código de sexo utilizado por las ecuaciones: M o F; sin valor si falta.
#   age: Edad en años, admite fracciones; debe pertenecer al dominio de la ecuación.
#   height_cm: Talla de pie en centímetros.
#   ethnicity: Clave de población declarada; no se infiere un grupo ausente.
#   measured: PEF medido en L/s o None; sin medición conserva predicho/LIN y deja porcentaje/z-score
#     en None.
# Devuelve: Dict con ecuación, predicho/LIN en L/s y porcentaje/z-score; None si no hay referencia
#     válida.
def reference(sex,age,height_cm,ethnicity,measured=None):
    if (sex not in ('M','F') or type(age) not in (int,float) or
            type(height_cm) not in (int,float) or not math.isfinite(age) or
            not math.isfinite(height_cm) or not 8.<=age<=80. or height_cm<=0):
        return None
    coefficients=COEFFICIENTS.get((sex,ethnicity,age>=(20. if sex=='M' else 18.)))
    if coefficients is None:return None
    intercept,a,a2,h_pred,h_lln=coefficients
    base=intercept+a*age+a2*age*age
    predicted=base+h_pred*height_cm*height_cm
    lln=base+h_lln*height_cm*height_cm
    see=(predicted-lln)/1.645
    if not all(math.isfinite(v) and v>0 for v in (predicted,lln,see)):return None
    valid=type(measured) in (int,float) and math.isfinite(measured) and measured>=0
    return dict(equation=EQUATION,predicted=predicted,lln=lln,
                percent=measured/predicted*100 if valid else None,
                zscore=(measured-predicted)/see if valid else None)

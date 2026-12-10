# Referencia gráfica flujo/volumen

La curva gris discontinua es una guía gráfica espiratoria, independiente de las
maniobras medidas, las tablas, los porcentajes, el LIN y los z-scores. Aparece en
FVC, Sumario y PDF. No se guarda como maniobra ni se usa en la interpretación.

El extremo horizontal utiliza la FVC predicha que corresponde al estudio,
incluidas las referencias originales de estudios importados. Los flujos provienen
de ECCS/ERS (Quanjer 1993), con coeficientes reproducidos en el manual del fabricante
[Office Medic Rev. J, páginas impresas 40–41, PDF 45–46](https://www.vectracor.com/wp-content/uploads/2023/08/OBS-690002-Office-Medic-Users-Manual-Universal-Smart-Rev.-J.pdf).
Se identifica en el gráfico como «Teórica · flujos ECCS 1993» para distinguir los
flujos auxiliares de las referencias de la tabla (por ejemplo, GLI Global 2022).

Dominios del manual: 18–70 años; hombres 155–195 cm y mujeres 145–180 cm.
De 18 a 25 años se emplean los flujos de 25 años. ECCS procede de población
europea; no se aplican multiplicadores étnicos adicionales. Fuera del dominio,
sin sexo/fecha de nacimiento/talla/FVC predicha válidos o en pruebas con jeringa,
la guía no se dibuja. La edad corresponde a la fecha del estudio.

Con H en cm y A en años (mínimo 25), todos los flujos en L/s:

| Flujo | Hombres | Mujeres |
| --- | --- | --- |
| PEF | 0.0614 H − 0.043 A + 0.15 | 0.0550 H − 0.030 A − 1.11 |
| FEF25 | 0.0546 H − 0.029 A − 0.47 | 0.0322 H − 0.025 A + 1.60 |
| FEF50 | 0.0379 H − 0.031 A − 0.35 | 0.0245 H − 0.025 A + 1.16 |
| FEF75 | 0.0261 H − 0.026 A − 1.34 | 0.0105 H − 0.025 A + 1.11 |

FEF25/50/75 indican porcentaje de FVC **ya espirado**, equivalentes a
MEF75/50/25 cuando MEF indica el volumen restante. Se unen mediante segmentos
(0,0), (10 % FVC,PEF), (25 % FVC,FEF25), (50 % FVC,FEF50),
(75 % FVC,FEF75), (FVC,0). La posición del pico al 10 % es una convención
ilustrativa del dibujo, **no** un volumen predicho por ECCS. No es una curva
GLI completa, ni un límite de normalidad, ni determina una evolución temporal
o una rama inspiratoria. No se fabrica una curva volumen/tiempo a partir de
estos puntos.

La construcción mediante flujos puntuales es una práctica documentada por
[custo med](https://www.customed.de/docs/pages/viewpage.action?pageId=26345473).
La escala del gráfico incluye tanto la referencia como todas las ramas medidas,
incluida la inspiración negativa, sin modificar sus valores.

## Proporción de los ejes

Los gráficos flujo/volumen conservan una distancia física igual para 2 L/s
verticales y 1 L horizontal, según [ATS/ERS 2019, Display](https://pmc.ncbi.nlm.nih.gov/articles/PMC6794117/).
Se amplía el rango visible alrededor de las curvas para respetar esa proporción
en paneles anchos, estrechos y en el PDF. No se aumenta la altura de la página,
no se recortan las ramas y no se modifican las coordenadas medidas. Las marcas
de los ejes corresponden al rango efectivamente dibujado.

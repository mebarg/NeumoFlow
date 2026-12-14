# Tabla FVC por etapas

La tabla FVC se abre en **vista Total** de forma predeterminada. En
**Configuración → FVC → Vista de la tabla de maniobras** se puede elegir
**Total** o **Compacta**. La elección se guarda automáticamente y se recupera
al abrir la aplicación; el botón de la tabla también actualiza esa preferencia.

Ambas vistas conservan la misma altura de fila (26 píxeles), la fila de
predichos, las separaciones PRE/POST, todas las maniobras y los resúmenes al pie
de cada etapa. Compacta sólo oculta columnas secundarias; no oculta etapas ni
sus resúmenes. La tabla queda por encima de los gráficos y la división se
puede ajustar arrastrándola.

Las filas de resumen muestran los mejores valores de las maniobras incluidas
por fase, según el resumen existente. La presentación no cambia la inclusión,
los resultados ni las referencias de los estudios. Predichos, etapas y resúmenes
se distinguen con fondos propios, incluso bajo estilos de escritorio oscuros.

## Orden de las maniobras

Dentro de PRE y POST se muestran primero las maniobras con mayor **FVC + FEV1**.
Se usan los valores guardados completos, sin redondearlos para ordenar. En
empates se conserva el orden previo; si falta uno de ambos valores, la maniobra
queda al final de su etapa. La clasificación se aplica al abrir el estudio y
al incorporar una nueva captura, tanto en Total como en Compacta.

No se mezclan etapas ni se desplazan las filas de predichos o resumen. Las
horas, datos, inclusión y selección para imprimir conservan su identidad. Las
curvas mantienen sus colores según el orden de adquisición, independientemente
del lugar de la maniobra en la tabla. Una maniobra excluida puede aparecer
arriba por su valor, pero sigue excluida de los cálculos del sumario.

## Progresión PRE → POST

La etapa de adquisición pertenece al estudio y es compartida por FVC, SVC y
MVV. Al seleccionar POST se guarda `workflow.post_started=true` en los
metadatos del estudio, sin sustituir las referencias originales. Desde ese
momento PRE queda deshabilitado para nuevas capturas en las tres pantallas.

El bloqueo se conserva al cerrar/reabrir y al exportar/importar `.espiro`.
Un estudio anterior que ya contiene una maniobra POST (incluida, excluida o
incompleta; FVC/SVC/MVV) también abre en POST y conserva el bloqueo aunque se
eliminen esas maniobras. Un estudio nuevo comienza en PRE.

Las maniobras PRE anteriores permanecen visibles para revisar curvas y su
inclusión. Durante una captura tampoco se puede cambiar de etapa. Al iniciar
una captura se vuelve a comprobar la etapa guardada para evitar registrar una
nueva maniobra PRE en un estudio que ya pasó a POST.


## Revisión de calidad por parámetro

La columna **Calidad** muestra los avisos de la maniobra y la evaluación separada
de FEV1 y FVC. No hay ventanas de revisión manual ni botones de confirmar o
descartar eventos. La selección del resultado final se controla con el tilde
**Incluir**, tanto para CPFS/D como para MIR. Se conservan el detector, las
marcas de la curva y las decisiones de estudios guardados anteriormente.
El volumen extrapolado no se muestra numéricamente: cuando supera su límite,
la columna muestra **BEV elevado** en rojo. Los valores originales se conservan.
La sospecha de interrupción no genera avisos, marcas ni revisión de calidad,
también al abrir estudios anteriores, porque puede confundirse con la meseta.

Durante la captura FVC con CPFS/D, el estado se vuelve verde con **Meseta
detectada · revisá la curva** cuando la variación de volumen del último segundo
no supera 25 mL después de detectar esfuerzo espiratorio. Los **6 s de
espiración** se indican en ámbar si todavía no hay meseta. Al alcanzar **15 s de
espiración**, el estado se vuelve verde con **criterio de fin alcanzado**, incluso
sin meseta. El tiempo se calcula desde el T0 extrapolado con la misma convención
que los parámetros finales, excluyendo preparación e inspiración previa. Se
emite un único pitido por captura al alcanzar meseta o 15 s. Estos indicadores
no detienen la captura ni certifican aceptabilidad completa. El verde de meseta
se retira si vuelve a aumentar el volumen antes de 15 s; una inspiración posterior
retira el aviso de fin. MIR conserva su aviso de curva estimada.

En CPFS/D, el gráfico volumen–tiempo conserva el margen para ver la inspiración
desde el inicio de la captura. En la curva flujo–volumen final, el inicio
espiratorio queda en cero de volumen y se conserva el resto de la adquisición.
El desplazamiento es visual y se aplica también a las marcas de calidad.

Referencia: [ATS/ERS 2019, fin de espiración forzada](https://academic.oup.com/ajrccm/article/200/8/e70/8497012).

La curva seleccionada muestra el intervalo sospechoso en ambos gráficos: ámbar
si está pendiente y rojo si una revisión guardada confirmó el evento. Las
sospechas descartadas no se marcan. Los resultados medidos y muestras originales
permanecen intactos, y las decisiones existentes se conservan al exportar `.espiro`.

La evaluación de FEV1 y FVC es independiente. Una sospecha de tos durante el
primer segundo desde el T0 guardado pone FEV1 en revisión; confirmarla conserva
esa advertencia, sin excluir automáticamente FEV1 ni FVC. Un cierre
glótico confirmado afecta FVC y, si intersecta el primer
segundo, también FEV1. La falta de meseta requiere revisar FVC cuando la duración
espiratoria es menor de 15 s, sin descartar por ese motivo FEV1. Alcanzar 15 s
satisface ese criterio de fin, pero no suprime avisos de mal inicio, tos o cierre
glótico. La aceptación por repetibilidad de FVC cuando no se alcanza meseta ni
15 s sigue requiriendo revisión del operador.
Las advertencias sobre los índices de flujo PEF/FEF también se conservan cuando
hay eventos sin descartar o problemas en los parámetros de base.

«Incluir» controla la selección completa: todos los parámetros medidos de las
maniobras tildadas aportan al compuesto, sumario, informe e historial, incluso
si hay un mal inicio, final sin meseta o artefactos pendientes o confirmados.
Solo destildar la maniobra la excluye. Las alertas no cambian los valores, no
borran muestras y no convierten valores ausentes en mediciones disponibles.
El borrador de interpretación exige al menos tres valores disponibles por cada
parámetro principal y comprueba la repetibilidad de esos valores por separado.
Se conservan las referencias y la calidad originales de Breeze. Al reabrir
capturas nativas anteriores, la pantalla aplica los filtros de avisos actuales
a la información guardada.

**Límites:** son reglas orientativas de ingeniería, no un detector clínicamente
validado ni una graduación ATS/ERS. «Sin alertas automáticas» requiere igualmente
revisión visual. El patrón de tos busca caída y recuperación del flujo en ventanas
de 150 ms con un umbral del mayor entre 0,5 L/s y 20 % del pico. El de cierre busca
flujo casi nulo durante 300 ms antes de que termine la parte activa; no puede
distinguir con fiabilidad todos los cierres terminales de un fin normal. No detecta
de forma fiable fugas, obstrucción de boquilla ni todos los esfuerzos submáximos.
Falta validar sensibilidad/especificidad con curvas reales etiquetadas.

Criterios de separación de parámetros: [ATS/ERS 2019, evaluación dentro de la
maniobra](https://pmc.ncbi.nlm.nih.gov/articles/PMC6794117/). Los umbrales de detección
de artefactos son propios de esta implementación y no se presentan como umbrales
validados por esa norma.


## Aviso de progreso de la sesión FVC

La franja junto a PRE/POST muestra el progreso automáticamente, sin abrir una
ventana adicional. Cuenta FEV1 y FVC por separado, únicamente entre maniobras
incluidas y con valores disponibles, aunque tengan alertas. PRE y POST no se
mezclan. El estado del dispositivo sigue en una etiqueta independiente.

- Al iniciar: realizar una maniobra.
- Con dos valores por parámetro repetibles: aviso ámbar, intentar un tercer valor.
- Con tres o más valores por parámetro y repetibilidad alcanzada: aviso verde,
  «Objetivo automático alcanzado». Suena una vez al alcanzarlo tras una captura.
- Con diferencias excesivas: aviso ámbar para mejorar repetibilidad.
- Con avisos de calidad: se indica repetir o revisar la curva.
- Con edad ausente o calidad original no evaluable: estado neutro, sin atribuir
  automáticamente aceptabilidad a datos importados/históricos.

La ayuda del indicador detalla los recuentos, la diferencia entre los dos mejores
FEV1 y entre las dos mejores FVC y los límites aplicados: 150 mL para mayores de
6 años; hasta 6 años, el mayor entre 100 mL y 10 % del mejor valor de cada parámetro.
Tras ocho intentos en adultos sin alcanzar el objetivo, se pide evaluar si
continuar. Nunca se detiene la prueba ni se impide guardar/imprimir por este aviso.

ATS/ERS 2019 propone tres FEV1 y tres FVC aceptables y repetibles como objetivo
(grado A). Dos mediciones aceptables repetibles pueden corresponder a grado B,
que puede ser clínicamente útil; no alcanzar A no prohíbe interpretar el estudio.
El grado se determina por separado para cada parámetro y fase.
[Norma: evaluación entre maniobras y tabla 10](https://pmc.ncbi.nlm.nih.gov/articles/PMC6794117/).

El color de NeumoFlow expresa el objetivo de los **controles automáticos
implementados**. No se presenta como una graduación ATS/ERS validada y requiere
revisión de curvas/esfuerzo. No cambia la selección de valores ni las reglas del
borrador de interpretación. La decisión de continuar o finalizar corresponde al
operador, considerando también la tolerancia del paciente.

## Inicio automático de SVC en CPFS/D

En SVC ya no se solicita pulsar «Comenzar esfuerzo lento». Se registra la
respiración tranquila y después la excursión máxima elegida (EVC o IVC).
La pantalla señala **Inicio estimado** mediante una línea vertical; la marca
aparece cuando la excursión se diferencia de las anteriores, ubicada
retrospectivamente al comienzo de esa fase. No detiene la captura ni decide
la inclusión de la maniobra.

El estimador `svc-excursion-onset-v1` compara el volumen de la fase preparatoria
(inspiratoria para EVC, espiratoria para IVC) con la mediana de hasta tres fases
previas del mismo sentido. Requiere al menos dos como referencia y un aumento
hasta el mayor de 1,8 veces la mediana o la mediana más 0,20 L. Son umbrales de
una **heurística de segmentación**, no límites clínicos de aceptabilidad ni
prueba de que se alcanzaron los volúmenes máximos. Falta validarla con registros
reales diversos. Si no puede estimar el inicio, conserva la captura e informa
el motivo; no inventa una marca ni IC/ERV. Sigue haciendo falta una referencia
espiratoria estable para informar IC y ERV.

La misma estimación se usa en vivo y al finalizar. El tiempo, su origen
`automatic` y la versión del estimador quedan guardados junto a la adquisición
completa; se muestran al reabrir y en la curva del informe. Las marcas manuales
anteriores siguen siendo legibles. La definición manual del intervalo de MVV
continúa vigente y no se altera.

## Cuatro respiraciones y ajuste opcional de IC/ERV

La guía de SVC cuenta cuatro respiraciones normales antes de pedir la excursión
máxima. Una pausa de flujo de al menos 0,20 s permite contar la última espiración
completa sin exigir una inspiración extra. La detección del esfuerzo sigue
siendo automática: las cuatro respiraciones son una guía de preparación, no un
bloqueo de captura ni un criterio de exclusión. Si se comienza antes, se registra
el aviso y se conservan los valores disponibles.

En una SVC guardada, seleccionar su fila y pulsar **Ajustar IC/ERV** abre una
ventana opcional. Se elige el nivel espiratorio de referencia haciendo clic en
el gráfico o cambiando su valor. La línea horizontal muestra ese nivel; la línea
vertical sigue indicando el inicio del esfuerzo. **Referencia automática**
recupera en la vista previa el nivel estimado originalmente, si existe.
Cancelar no modifica el estudio. Guardar cambia únicamente IC y ERV y añade el
historial de referencias; no cambia SVC, curva, muestras, etapa ni inclusión.

Con volumen positivo espiratorio y extremos originales `Vmin`/`Vmax`, se usa
`IC = referencia − Vmin` y `ERV = Vmax − referencia`; por tanto `IC + ERV = SVC`.
La referencia debe quedar entre esos extremos. Se comprueba que la SVC guardada
coincida con el recorrido de la curva antes de permitir un ajuste; no se aplica
esta corrección a curvas de escala o procedencia incompatibles. Una huella del
registro vincula el ajuste a la curva y su historial se valida al importar.
Los valores ajustados y la referencia llegan al sumario y al informe.

Esta guía y la herramienta son compartidas por las mediciones SVC compatibles.
El controlador MiniSpir aún declara FVC exclusivamente; para habilitar su SVC
falta contrastar la secuencia USB SVC de Winspiro. No se sustituye una SVC por
una descarga FVC ni se aplica procesamiento CPFS a los datos MIR.

# SVC y MVV

Para MIR MiniSpir II, consultar [SVC espiratoria/inspiratoria nativa](mir-svc.md) y
[MVV automática nativa](mir-mvv.md): tiene
protocolo USB, reloj y parámetros propios; no usa el cálculo de resultados CPFS descrito
a continuación. MVV MIR finaliza por el equipo y conserva su resultado A2.

Las pestañas **FVC / SVC / MVV / Sumario** pertenecen al mismo estudio. SVC y
MVV usan el flujo firmado y el ambiente de adquisición de CPFS, con el mismo
cero digital que FVC. Cambiar entre las tres pantallas no repite el cero.
Salir del estudio libera el equipo. El botón **Flujo cero** permite repetirlo.

Los gráficos SVC/MVV usan la misma orientación en ambos equipos: inspiración
hacia abajo y espiración hacia arriba. En MiniSpir se invierte únicamente el
volumen dibujado, tanto en vivo como al reabrir y generar el informe. La curva
nativa guardada/exportada y los parámetros calculados por el equipo se conservan.

## Uso

1. Abrir el estudio y elegir SVC o MVV. Esperar a que termine la preparación.
2. Elegir PRE/POST. Ambos equipos usan una única SVC, sin selector EVC/IVC;
   para MVV CPFS/D se elige el intervalo (12/15 s). MiniSpir conserva su finalización nativa.
3. Pulsar **Espacio** o **Iniciar maniobra**. Se grafica toda la captura,
   incluida la respiración preparatoria y los tramos de flujo cero.
4. En SVC, esperar el aviso de cuatro respiraciones consecutivas
   estables (MiniSpir requiere además «perfil listo» del equipo); realizar inspiración máxima y espiración lenta completa, volver
   a respirar normalmente y finalizar. No hay botón para marcar el esfuerzo:
   el inicio se estima automáticamente. En MVV, pulsar **Comenzar
   intervalo MVV** al terminar la preparación e iniciar la respiración máxima.
5. Espacio finaliza manualmente. MVV también termina automáticamente al llegar
   al intervalo marcado. La captura completa tiene un límite de 60 s.
6. Las maniobras con un resultado SVC/MVV válido quedan incluidas por defecto;
   las incompletas quedan excluidas. Revisar la curva y las comprobaciones y
   destildar **Incluir** para descartarlas del sumario y PDF.
7. **Borrar excluidas** elimina, previa confirmación, todas las maniobras sin
   tilde de la pestaña actual (SVC o MVV, PRE y POST), como en FVC. Conserva las
   incluidas y no afecta las otras pestañas ni otros estudios. La inclusión
   inicial no certifica calidad clínica y no cambia selecciones históricas.

La marca MVV se toma en el hilo USB y en tiempo de muestras; SVC estima el
inicio sobre la misma curva de muestras. Durante la captura se bloquea el cambio de página, fase y protocolo.
Para repetir otra maniobra se conserva el stream y su cero.

## Cálculo y alcance

Motor versionado `svc-mvv-v3`, muestras continuas a 100 Hz. Las mediciones usan
el flujo calibrado y corregido por ambiente una sola vez, sin nuevos filtros
ni modificación de las mediciones FVC.

**SVC CPFS/D:** una única maniobra (`svc-single-v1`), sin elegir dirección.
Se detecta el inicio máximo tras cuatro respiraciones consecutivas estables
y se mide la mayor excursión de volumen en cualquiera de los dos sentidos,
incluida una inspiración final mayor. El sentido medido se conserva internamente.
La base es estable cuando los niveles de fin de espiración de los últimos
cuatro ciclos están dentro del 15% de la mediana del VT. El contador y el
aviso sonoro usan esa misma condición; contar cuatro ciclos no basta. Hay
una banda muerta de 0,02 L/s y se descartan segmentos de menos de 0,12 s o 25 mL
para evitar contar oscilaciones pequeñas. Esto es una regla de segmentación
de la aplicación, no un umbral clínico de aceptabilidad.

Con base estable se calculan IC y ERV relativos al nivel espiratorio de base;
sin ella se dejan sin informar. VT es el promedio de los últimos cuatro ciclos.
Un esfuerzo automático sin esa preparación conserva la curva, sin resultado
SVC incluido por defecto. El análisis explícito de marcadores antiguos se
mantiene para compatibilidad; no se reescriben mediciones históricas.
Se comprueba meseta de menos de 25 mL en 1 s al final del esfuerzo y se avisa
si dura más de 15 s. La detección de base estable emite un aviso sonoro y la
meseta emite dos. El operador termina la captura: no se corta automáticamente
SVC al detectar una meseta. Debe supervisar la duración y finalización del
esfuerzo, además de fugas, esfuerzo máximo y cierre glótico.

**MVV:** sólo se integra el flujo espiratorio positivo del intervalo marcado:
`MVV = volumen espirado × 60 / segundos reales`. No se suma la inspiración,
no se incluye la preparación ni se extiende artificialmente la curva. Un
intervalo menor de 12 s conserva una estimación provisional en los datos y
la ayuda de la celda, pero no un valor MVV para el sumario. Se requieren al
menos dos ciclos completos detectados. Se informa VT medio por ciclo y
frecuencia calculada entre los finales de ciclos completos. No se evalúa
automáticamente si el esfuerzo fue máximo. La prueba requiere supervisión y
puede provocar fatiga o mareo.

**Sumario:** SVC y MVV máximas entre las maniobras incluidas de cada fase;
IC promedio entre las SVC incluidas que tienen IC válida; ERV y VT de la SVC
máxima. Se muestra la cantidad de maniobras incluidas y la diferencia entre
las dos mayores. Para SVC se muestra el umbral de repetibilidad de 150 mL
(o 100 mL hasta los 6 años) o 10%, el menor. Se indica el mínimo de tres SVC o
dos MVV. Estas comprobaciones no certifican calidad ATS/ERS ni normalidad.

Se pueden elegir referencias por parámetro en Configuración → FVC:
SVC con predicho de FVC o GLI 2021 VC; IC/ERV con GLI 2021; MVV con
Polgar/Zapletal2/ITS como compatibilidad Breeze, sólo predicho y porcentaje.
GLI 2021 permite LIN/z dentro de su población y rango; la aproximación FVC→SVC
y las opciones MVV no tienen LIN/z. Ver [ecuaciones-referencia.md](ecuaciones-referencia.md).

El borrador de interpretación automática incluye FVC, SVC y MVV, usando sólo
las maniobras incluidas y las referencias guardadas en el estudio. Para SVC
informa VC máxima, IC promedio y los valores disponibles de ERV, VT, EVC e IVC;
comprueba la repetibilidad de la SVC única CPFS/D y conserva las agrupaciones
EVC/IVC separadas para las mediciones nativas MIR (ATS/ERS 2019). La comparación
con el LIN se limita cuando faltan maniobras comparables o repetibilidad; una VC
baja no confirma restricción sin TLC. Para MVV informa el máximo medido, predicho
y porcentaje cuando están disponibles, y compara las dos mayores maniobras
(ATS/ERS 2005). No inventa LIN, normalidad, VT, FR ni un intervalo de análisis a
partir de la duración de la curva del MiniSpir. Los cambios PRE/POST de SVC/MVV
son descriptivos, sin aplicarles el criterio de respuesta broncodilatadora de FVC.
El borrador es editable y se agrega al texto existente tras revisión del operador.

El informe imprime una página por prueba disponible, en orden FVC, SVC y MVV.
FVC conserva su tabla, curvas e interpretación habituales. SVC y MVV tienen
cada una encabezado, identificación, tabla propia con predichos/porcentajes y
gráfico con las mejores curvas incluidas de PRE y POST superpuestas y distinguidas
por color. PRE y POST no generan hojas adicionales. La tabla SVC usa el resumen
del estudio, incluido el promedio de IC; puede diferir del IC de la curva trazada.
Cada página lleva un pie discreto con las referencias de esa prueba, modelo
del equipo tomado de las maniobras guardadas y versión de NeumoFlow.
Se imprime en 7 pt, separado del contenido y reservado también en las hojas
de continuación. Los bloques técnicos de validación, serie, firmware, lecturas,
BTPS y correcciones no se imprimen; permanecen en los datos originales.
El bloque informativo del sumario en pantalla muestra únicamente las referencias,
sin avisos de validación ni trazas técnicas del equipo.
La versión del pie coincide con la compilación instalada. En el repositorio se
obtiene de la etiqueta Git alcanzable; en los instaladores se incorpora desde
la versión de construcción de GitHub Actions. No consulta GitHub al imprimir.
Las excluidas/incompletas no generan páginas. Si sólo hay SVC/MVV, no se agrega
una hoja FVC vacía. Se aplica tanto al PDF como a vista previa e impresión.
Las tres páginas comparten el mismo espaciado de encabezado e identificación.
La fecha/hora del estudio se destaca a la derecha en negrita de 11 pt,
en la primera fila junto a paciente y sexo, sin una fila adicional.
La identificación tiene dos columnas: paciente/DNI/edad y sexo/peso/altura.
Fecha de nacimiento y Ref. no se muestran en este bloque; las ecuaciones
correspondientes a cada prueba se describen junto a sus resultados.

El texto **Informe** se imprime una sola vez, después de los gráficos
de la última prueba disponible (FVC, SVC o MVV). Se reserva espacio en esa hoja;
si el texto es extenso, continúa en hojas siguientes sin recortarse.
El sumario en pantalla reúne los gráficos FV, VT, SVC y MVV de las maniobras
incluidas. Con ancho suficiente aparecen en una fila; en ventanas más angostas
se distribuyen en filas. SVC/MVV muestran las mismas curvas PRE/POST que el PDF
y desaparecen si no hay resultados válidos incluidos de ese tipo.

## Persistencia e intercambio

Tabla separada `respiratory_measurements`: tipo, fase, inclusión, JSON de
resultados/procesamiento/ambiente, curva completa y muestras originales. Todas
las capturas con resultado válido se guardan incluidas y las incompletas excluidas.
La migración es aditiva y
no cambia las maniobras FVC existentes.

`.espiro` versión **3** conserva SVC/MVV. Sigue leyendo versiones 1 y 2. Reemplazar
un estudio sustituye también sus SVC/MVV en la misma transacción con respaldo
previo. Las instalaciones anteriores rechazan la versión 3 en lugar de perder
estas mediciones silenciosamente. La importación **desde Breeze continúa
limitada a FVC**; el nuevo registro nativo no decodifica aún sus pruebas SVC/MVV.

## Referencias y verificación

- ATS/ERS 2019, sección VC/IC, procedimiento, estabilidad, meseta y repetibilidad:
  https://pmc.ncbi.nlm.nih.gov/articles/PMC6794117/
- ATS/ERS 2005, sección MVV, intervalo de 12–15 s:
  https://doi.org/10.1183/09031936.05.00034805

Pruebas sintéticas: EVC/IVC conocidas, base inestable, ausencia de marca,
MVV de 60 L/min, preparación excluida, intervalo incompleto, datos discontinuos,
parada USB exacta, persistencia, selección, teclado, sumario, informe e intercambio
con reemplazo y rollback. PDF de prueba revisado mediante renderizado de Poppler.
Se verifica la inclusión inicial de resultados válidos, la exclusión de capturas
incompletas y el borrado de excluidas con confirmación/cancelación, conservando
las incluidas, otras modalidades y otros estudios.
Falta la validación funcional con el espirómetro y maniobras supervisadas reales;
las pruebas sintéticas no acreditan por sí mismas validez clínica o regulatoria.

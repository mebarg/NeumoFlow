# SVC espiratoria e inspiratoria con MIR MiniSpir II

En Configuración → Espirómetro seleccionar **MIR MiniSpir II**. Crear o abrir
un estudio y entrar a **SVC**. La pantalla ofrece una sola maniobra, sin elegir
EVC/IVC, igual que CPFS/D. Se usa Iniciar/Finalizar o Espacio. Esperar cuatro
respiraciones consecutivas estables y el aviso nativo «perfil listo»; después
inspirar completamente y espirar lenta y completamente. Volver a respiración
tranquila y finalizar. El equipo identifica el recorrido realmente medido.
La captura tiene un límite de 60 segundos. Cerrar Winspiro para liberar el USB.

El contador de preparación usa diferencias de los volúmenes y tiempos nativos
exclusivamente para orientar al operador. No representa un flujo medido ni se
utiliza para calcular VC, IC, ERV u otros resultados. El aviso para comenzar
requiere tanto cuatro ciclos estables como la señal de perfil listo del
MiniSpir; recibir esa señal sola no produce el aviso sonoro. El comando USB
SVC sigue siendo `02` y se conservan los resultados A2 y la curva originales.

Los valores se guardan en SVC, separados de FVC. Revisar la curva y usar
**Incluir** para seleccionar la maniobra en el sumario. Reapertura, transferencia
`.espiro` conserva datos y aviso de validación. El PDF conserva los resultados
y presenta referencias, modelo y versión de NeumoFlow en un pie pequeño, sin
los bloques técnicos de validación. No se excluyen resultados
automáticamente por los avisos. No se modifica la calibración al medir SVC.

## Alcance implementado

- VC, EVC e IVC del instrumento, con la curva de volumen nativa completa.
- Tiempo según el intervalo `40` del equipo, sin usar el reloj USB como eje
  fisiológico ni aplicar el procesamiento CPFS de 100 Hz.
- Lectura de condiciones antes de cada SVC en modo paciente, con alcance
  `before-this-svc`, sin reaplicar BTPS o coeficientes del host.
- La captura normal pide dirección automática (`requested_direction=None`);
  el resultado conserva EVC/IVC y la dirección informadas por el equipo.
  La API mantiene solicitudes explícitas para compatibilidad histórica y
  conserva los avisos de discrepancia de esos registros antiguos.
- Con perfil respiratorio medido se informan IC, ERV, VT, VE, frecuencia,
  TI, TE, VT/TI y TI/Ttot del equipo. Sin perfil, quedan sin informar.
  La revisión IC/ERV de una curva guardada funciona sin conexión USB, también
  para registros importados de Winspiro. Permite editar IC y obtiene ERV como
  VC nativa menos IC. Conserva VC, curva, bloque nativo, valores originales e
  historial; identifica los valores modificados como ajuste del operador.
  La curva se muestra con inspiración hacia abajo. No permite mover una línea
  de base en MIR: los extremos muestreados pueden diferir de la VC del equipo.
  CPFS/D conserva su editor gráfico de referencia espiratoria.
- Sin clasificación de calidad ni liberación clínica.

## Evidencia del 02/12/2026

`captura_svc_1.pcapng` y la base cerrada proporcionada identifican Trial 2871.
La regresión conserva hashes en `tests/fixtures/mir_svc_20261202.json`,
sin datos filiatorios. El video `Videocaptura de pantalla_20261202_152616.webm`
muestra el mismo resultado SVC/EVC 3,85 L. El registro contiene 997 operaciones
vendor/bulk seleccionadas y 123 registros de volumen. La curva guardada es
exactamente la concatenación de `40 00 6C` y los 123 registros `20`.

Inicio: identidad (`00`/bulk32), consulta IN `02` → `40 00 6C`.
Adquisición: polls IN `01`, `20`/BE16 para volumen; `FF` no aporta muestras.
Parada: OUT `1B`, ACK `04`, consulta A2 → longitud BE32=120 y bulk120.
No se consulta A3. En esta captura no hay escrituras de calibración.

El intervalo `0x006C` son 108 ms y coincide con `TrialsCurves.Step=0,108`.
El volumen se convierte mediante `(BE16−5000)/100` L, también respaldado
por el parser nativo `0x24e9935..0x24e9983`. La orientación de la curva nativa
es positiva al inspirar y negativa al espirar. El campo de flujo del contrato
de muestras es una derivada con signo espiratorio positivo, marcada como
derivada; no es flujo medido y no se usa para calcular SVC ni calidad.
La curva almacenada usa coordenadas de volumen, con canal de flujo nulo sólo
como adaptación al visor. Los registros originales permanecen en `svc_stream`.
La presentación en vivo, al reabrir y en informes invierte únicamente el volumen
dibujado para igualar CPFS/D: inspiración hacia abajo y espiración hacia arriba.
Se mantienen la curva nativa guardada/exportada y todos los resultados del equipo.

En A2, banderas=2; palabras 42 y 45 contienen 385. Coinciden con EVC y VC
3,85 L de la base. Como ambas palabras son iguales en la evidencia, el códec
se restringe al perfil EVC con igualdad 42=45 y valor positivo; no pretende
resolver el orden de todos los parámetros SVC para otros formatos. El dato
`svc` se conserva del bloque A2, sin reemplazarlo por el rango de la curva.
Los otros parámetros del perfil permanecen sin mapear.

La adquisición combinada con auditoría paciente se prueba componiendo
registros de condiciones de otra sesión y la captura SVC: esa composición
es una prueba de integración, no evidencia física de la nueva secuencia.
Hace falta una SVC en NeumoFlow para comprobar físicamente ese recorrido.
`tests/test_mir_svc.py` también verifica alternancia FVC/SVC/FVC, worker,
perfiles rechazados, selección manual, reapertura, exportación y avisos PDF.

## Perfil respiratorio completo: instrucciones oficiales consultadas

La [guía rápida MIR MiniSpir para WinspiroPRO, página 4](https://spirometry.com/media/spirometry-wp-content/uploads/2020/04/Quickguide-MINISPIR-2.pdf)
indica registrar tres o cuatro respiraciones tranquilas similares hasta que
aparezca el mensaje VC/IVC de perfil medido. Luego inspirar lenta y completamente
y espirar lenta y completamente. En Winspiro se finaliza con Enter o según
su finalización automática documentada. NeumoFlow mantiene su botón/Espacio;
no incorpora por esta consulta el detector ni la parada automática de Winspiro.

Las respiraciones tranquilas se describen como opcionales para obtener VC
aislada. Para medir reservas y capacidad inspiratoria hace falta un nivel
espiratorio de referencia estable. El [estándar ATS/ERS 2019, procedimiento
de VC](https://academic.oup.com/ajrccm/article/200/8/e70/8497012?login=false)
define estabilidad con al menos tres respiraciones y variación de fin de
espiración dentro del 15 % del volumen corriente. También describe la variante
IVC: espiración completa seguida de inspiración completa y retorno a respiración
normal. No se promete que una única secuencia informe todos los parámetros.

La captura proporcionada para habilitar EVC no contiene varios ciclos
tranquilos antes del esfuerzo. Una nueva captura en Winspiro con perfil
estable, VC y, cuando se mida, IVC permitirá comparar campos no nulos de
IC/ERV/VT y sus posiciones A2. Ese cotejo se completó para VC el 02/12 a las
15:44, como se describe a continuación; el cotejo IVC se agregó después.

Tras la implementación inicial, pasan 313 pruebas generales, incluidas
109 pruebas MIR. Sigue pendiente la primera SVC física desde NeumoFlow.

## VC con perfil respiratorio del 02/12/2026, 15:44

La captura `captura_vc.pcapng` y la base cerrada identifican Trial 2877.
Sus hashes, las 1359 operaciones vendor/bulk, los parámetros de ese ensayo
y el catálogo nominal/unidades de Winspiro se conservan en
`tests/fixtures/mir_vc_profile_20261202.json`, sin datos de la ficha.
El video `Videocaptura de pantalla_20261202_154422.webm` muestra los ciclos
tranquilos y el aviso de inicio del esfuerzo antes de la excursión máxima.

Se observaron 185 registros `20`, un aviso `01 00 00` durante la adquisición
y el A2 final de 120 bytes. El aviso coincide con «INICIAR AHORA PRUEBA VC / IVC»
en el video; se conserva fuera de `svc_stream`, porque Winspiro guarda
exactamente `40 00 6C` + los 185 registros `20` (558 bytes) como CurvePoints.
No se interpreta el aviso como aceptación ATS/ERS ni maximalidad.

En el perfil observado, banderas A2=3 habilita los campos respiratorios;
el perfil previo sin respiraciones tranquilas tenía banderas=2 y ceros en
esos campos. La primera decodificación exigía flags 2/3, IVC nula y EVC=VC
positiva. El cotejo IVC posterior amplía el mapeo según el catálogo, como se
describe al final de este documento.

| Campo | Palabra A2 (base cero) | ID en base | Valor y unidad |
| --- | ---: | ---: | --- |
| EVC | 42 | 23 | 4,02 L |
| IC | 44 | 25 | 3,25 L |
| VC | 45 | 26 | 4,02 L |
| ERV | 46 | 27 | 0,77 L |
| VT | 47 | 28 | 0,75 L |
| VE | 48 | 29 | 21,95 L/min |
| FR | 49 | 30 | 29,01 min⁻¹ |
| TI | 50 | 31 | 0,94 s |
| TE | 51 | 32 | 1,12 s |
| VT/TI | 52 | 33 | 0,79 L/s |
| TI/Ttot | 53 | 34 | 0,45 |

Todos se convierten con divisor 100. El catálogo establece ID23=EVC e
ID26=VC; en los dos ensayos disponibles sus valores son iguales, por lo
que se conserva esa igualdad como condición de admisión del perfil.
La palabra 43 y el parámetro ID24 permanecen en cero; no validan IVC.
Los parámetros se conservan tal como vienen de A2, sin recalcularlos entre
sí ni desde la curva. Los ceros no medidos se representan como ausentes.

El worker propaga el aviso de perfil listo y la pantalla lo conserva durante
el esfuerzo. La tabla muestra los campos adicionales cuando hay valores;
el sumario/PDF conservan VE, FR y tiempos de la maniobra seleccionada con
mayor SVC, y mantienen el promedio de IC de las maniobras incluidas.
`tests/test_mir_svc.py` verifica replay exacto, aviso único, igualdad con
la base, aislamiento de cada palabra, tabla, sumario, reapertura y exportación.
La prueba paciente con auditoría sigue siendo una composición de sesiones;
todavía hace falta verificar físicamente el nuevo recorrido en NeumoFlow.

Informes locales: `tmp/mir-vc-perfil-20261202/`, con la extracción USB,
snapshot privado de sólo lectura, catálogo y resultado NeumoFlow.
Tras este cambio pasan las 316 pruebas generales, incluidas 112 MIR.

## IVC del 02/12/2026, 15:51

`captura_ivc.pcapng`, el video
`Videocaptura de pantalla_20261202_155111.webm` y la nueva base cerrada
corresponden a Trial 2879. El fixture `mir_ivc_20261202.json` conserva
hashes, las 1195 operaciones vendor/bulk seleccionadas y únicamente la
curva, parámetros y catálogo del ensayo, sin datos de la ficha.

El recorrido USB es el mismo `00`/identidad, IN `02` → `40 00 6C`, polls
`01` con volúmenes `20` y aviso `01 00 00`, OUT `1B`/ACK `04` y descarga A2
de 120 bytes. No se descarga A3. Los 118 volúmenes de la captura, junto con
el encabezado, coinciden exactamente con los 357 bytes CurvePoints de
Winspiro. El intervalo coincide con Step=0,108 s. La curva conserva la
espiración preparatoria negativa y la inspiración máxima positiva.

La palabra 42 y el parámetro EVC/ID23 son cero, mientras que la palabra 43
y el parámetro IVC/ID24 contienen 405 / 4,05 L. La palabra 45 y VC/ID26
también son 405 / 4,05 L. Esta evidencia distingue los tres campos; el
catálogo describe VC como el máximo entre EVC e IVC. El códec comprueba
esa relación sin reemplazar el valor VC informado por el equipo.

| Campo | Valor y unidad |
| --- | --- |
| IVC / VC | 4,05 L |
| IC | 3,26 L |
| ERV | 0,79 L |
| VT | 0,74 L |
| VE | 25,50 L/min |
| FR | 34,15 min⁻¹ |
| TI | 0,80 s |
| TE | 0,95 s |
| VT/TI | 0,92 L/s |
| TI/Ttot | 0,45 |

IVC queda habilitada en el selector SVC. No requiere un nuevo comando de
inicio: la dirección es una indicación al operador y se conserva como
`requested_direction`; los parámetros A2 identifican la dirección medida.
Si el equipo informa sólo la dirección opuesta a la solicitada, el resultado
mantiene sus campos originales y el aviso se conserva en tabla, sumario y PDF.
Los campos de la otra dirección no medida se representan como ausentes,
conservando el cero original en los bytes A2.

La tabla incluye EVC e IVC por separado. El sumario conserva el mejor valor
incluido de cada dirección, VC mayor, promedio de IC y los restantes campos
de la maniobra con VC mayor. Los contadores y diferencias de repetibilidad
se calculan por fase y dirección: una EVC y una IVC no cuentan como dos
repeticiones de la misma maniobra. La exclusión sigue siendo manual.

El perfil admite los campos de ambas direcciones con la regla MAX del
catálogo; no hay todavía una captura con EVC e IVC simultáneamente no nulas.
Las regresiones comprueban las dos direcciones observadas separadamente,
el aviso ante selección opuesta, alternancia FVC/EVC/IVC/FVC, persistencia,
exportación y el sumario combinado de EVC e IVC de dos registros distintos.
La prueba paciente sigue componiendo la auditoría de otra sesión con la
captura nativa; la primera adquisición física EVC/IVC en NeumoFlow permanece
pendiente. No se amplía la liberación clínica.

Informes y pantalla local: `tmp/mir-ivc-20261202/`.
Tras habilitar IVC pasan las 319 pruebas generales, incluidas 115 MIR.

# MIR MiniSpir II: FVC/SVC/MVV en validación y pruebas con jeringa

El controlador `mir-minispir-ii` permite conectar por USB el MiniSpir II
observado en las capturas, iniciar una FVC, visualizar pulsos de flujo y
descargar los resultados del instrumento al finalizar. Se incluye en
**Configuración → Espirómetro → MIR MiniSpir II**.
La interfaz no muestra las leyendas de validación en el nombre del equipo,
las guías ni las tablas FVC/SVC/MVV. La presentación de registros anteriores
también usa estos textos, conservando avisos útiles y los datos originales.
Desde el 02/12 también permite [SVC espiratoria/inspiratoria nativa en validación](mir-svc.md),
con registros de volumen y parámetros del equipo separados de FVC.
Incluye [MVV automática nativa en validación](mir-mvv.md), contrastada con
la captura USB, video y base de Winspiro del 02/12 a las 22:58.
Desde el 01/12/2026 también permite adquisición en una ficha normal de paciente
como **versión de validación, sin liberación clínica**. La ficha «sin BTPS»
mantiene las pruebas con jeringa. La evidencia histórica de abajo corresponde
a pruebas de banco; no se reclasifica como evidencia clínica retrospectivamente.

## Consulta sin el equipo conectado

Los estudios guardados se pueden consultar e imprimir sin conectar el MiniSpir.
Si no aparece por USB al abrir un estudio, se muestra un estado de desconexión
sin ventana de error ni traceback. Al terminar ese intento, FVC, SVC y MVV
ofrecen **Conectar equipo** para reintentar la preparación. Cuando esté listo,
el botón vuelve a **Iniciar maniobra**; reconectar no inicia una captura.
La ausencia del equipo no modifica las curvas ni resultados guardados.

## Pie del informe

El informe impreso y el PDF llevan en el pie, con fuente de 7 pt, las referencias,
el modelo de equipo de las maniobras guardadas y la versión de NeumoFlow.
Los bloques de validación y trazas de serie/firmware, lectura, BTPS y correcciones
se conservan en los datos, pero no se imprimen. El sumario muestra únicamente
las referencias en su bloque informativo.

## Selección de maniobras

El operador controla la inclusión en el resultado final con el tilde **Incluir**.
Se retiraron el botón y la ventana de revisión de FVC/FEV1, también para CPFS/D.
Los avisos de calidad siguen siendo informativos y no excluyen valores. Se
muestra el volumen extrapolado (BEV) en mL y se conservan los avisos de tos
y otros hallazgos. No se presenta una clasificación que dependa de la ventana
retirada.
Las revisiones ya guardadas se conservan al reabrir y exportar estudios para
mantener la compatibilidad; no se solicita una revisión adicional al operador.

## Modo paciente de validación (01/12/2026)

En una ficha normal, el contexto es `mir-device-patient-validation-v1`,
`mode=patient`, `status=patient-validation` y `clinical_release=false`.
No se añaden multiplicadores del host ni factores CPFS/D. No se escribe
calibración al iniciar una FVC. Se conservan los parámetros A2 del instrumento.

Antes de **cada** captura, estando inactivo el equipo, se ejecuta la lectura
de identidad/81/FE/FD/87/identidad ya observada en la auditoría. La identidad
debe mantenerse. Un fallo de lectura o cambio de serie impide iniciar `08`.
La consulta se repite al empezar otra maniobra y nunca reutiliza una lectura
anterior como si fuera nueva. La combinación de auditoría y FVC se comprobó
con transporte simulado y en el registro físico del 01/12 a las 18:24,
descrito al final. Sigue pendiente el ensayo con entrada controlada.

Cada resultado conserva identidad, firmware, coeficientes raw y porcentajes,
respuesta `87`, política de BTPS, instante UTC y alcance `before-this-fvc`
en `mir.measurement_conditions` y en el contexto ambiental. El instante de
lectura **no es la fecha de calibración** del equipo. `87` sigue sin asignarse
a una dirección. Guardado, reapertura, exportación `.espiro`, avisos del informe
y la versión de validación conservan esa procedencia. La interpretación
automática muestra los valores, pero no emite un patrón clínico para esta versión.

El alcance de presentación es FV/VT **espiratoria** para el formato observado.
EVol/BEV y FET vienen de A2; no se vuelve a calcular T0 a partir del reloj USB.
El segmento inspiratorio A3 se conserva raw y se proyecta experimentalmente
en FV mediante la rama estática descrita al final; aún no es una curva inspiratoria
validada punto a punto contra llamadas gráficas reales. Si falla la proyección final, el modo paciente deja las gráficas
finales vacías y conserva métricas y datos; no usa como sustituto el reloj USB.
Los estudios de banco históricos mantienen su presentación existente.

La calidad muestra los cuatro avisos del perfil MIR QStandard=1 contrastado.
Sin revisión del operador, FEV1 y FVC tienen aceptabilidad/usabilidad explícitamente **desconocidas** y
no reciben un grado ATS/ERS a partir de esos avisos. El progreso de sesión
calcula por separado cantidad, diferencia entre los dos mejores valores y
repetibilidad de las maniobras tildadas. No transforma repetibilidad numérica en aprobación de calidad. Los avisos
no excluyen parámetros; solamente el tilde Incluir controla esa decisión.

### Estado de los puntos de liberación

| Punto | Comprobado en software | Evidencia pendiente |
| --- | --- | --- |
| Modo paciente y BTPS | Contexto separado; sin reaplicación; lectura previa por FVC y trazabilidad persistida; registro físico conjunto del 01/12 | Ensayo con entrada controlada y validación clínica del contexto |
| Resultados y curvas | Replay estricto del 30/11; 12 métricas y 92 valores almacenados coinciden con Winspiro; FV/VT espiratoria contrastada previamente con TeeChart | Otros formatos; rama inspiratoria; validación física independiente |
| Calidad | Avisos MIR observados, contadores y repetibilidad; selección manual conservada | Aceptabilidad/usabilidad por parámetro y graduación clínica, sin inferirlas de QStandard=1 |
| Documentación | Alcance, fuentes, limitaciones, pruebas y recorrido reproducible | Revisión y validación por responsable clínico; no se sustituye con una marca de software |

`tests/test_mir_patient.py` combina deliberadamente la auditoría grabada del
29/11 y la FVC grabada del 30/11 para probar la integración. **No afirma que
esos coeficientes sean los de la maniobra del 30/11.** Comprueba también lectura
nueva entre maniobras, fallo antes de iniciar, identidad, guardado/reapertura,
exportación, informe, exclusión manual y ausencia de gráficos finales inventados.

No hace falta recalibrar para probar este cambio. El ensayo pendiente con
entrada controlada es una FVC con la **jeringa** asociada a una ficha de validación
identificada como prueba, usando el recorrido de modo paciente; no se interpreta
clínicamente ni se mezcla con un estudio real. Deben conservarse el registro
JSONL completo y el estudio exportado. Eso comprueba el nuevo recorrido USB,
no valida por sí solo el uso clínico ni el comportamiento en personas.

## Primera prueba física

1. Cerrá Winspiro y liberá el USB de VirtualBox: un único programa debe
   controlar el equipo. Conectá un único MiniSpir II.
2. Seleccioná MIR en Configuración y abrí una ficha de prueba identificada
   como **jeringa / sin BTPS**. No reutilices una ficha de paciente.
3. Creá un estudio, abrí FVC e iniciá la maniobra como con el CPFS. El
   controlador prepara la conexión y consulta la identidad del equipo.
4. Iniciá la captura, realizá un ciclo completo de la jeringa y finalizá
   con el botón habitual. No hay puesta a cero ni calibración CPFS para MIR.
   La captura se limita a 30 segundos de reloj del host aunque no haya flujo.
5. Comprobá los resultados guardados frente a Winspiro usando maniobras de
   referencia. Conservá el registro USB y, si se captura con Wireshark,
   identificá el archivo y la velocidad usada: media, rápida o lenta.

La prueba física del 28 de noviembre de 2026 confirmó la escritura, la
lectura inmediata y la persistencia tras reconectar por USB en un MiniSpir II
1.9. La verificación posterior con jeringa de 3 L se resume más abajo. Las
pruebas automáticas usan respuestas grabadas y USB simulado.

## USB y acceso

Perfil físico: VID `152b`, PID `0003`, interfaz 0, configuración 1, bulk IN
`81` y OUT `02`. No se elige por dirección temporal de bus. La identidad
de 32 bytes debe coincidir con el perfil observado: códigos `0D/C2`, firmware
ASCII `1.9` y serie ASCII de seis caracteres. Otra versión se rechaza y se
conserva el registro, en vez de adivinar su protocolo.

En Linux, el DEB incluye `69-neumoflow-mir.rules` con acceso `uaccess`
limitado al equipo. Para ejecutar desde fuentes sin tener la regla instalada,
el administrador puede instalarla y recargar las reglas:

```sh
sudo install -m 644 packaging/linux/69-neumoflow-mir.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Después desconectá y reconectá el USB desde una sesión local de escritorio.
No hace falta ejecutar NeumoFlow como root.

En Windows, PyUSB necesita un controlador compatible con libusb/WinUSB para
este equipo. El instalador USB CPFS de NeumoFlow no configura MIR. El driver
MIRUSB de Winspiro no proporciona directamente esta interfaz PyUSB. No se
cambia ningún controlador del sistema automáticamente; preparar Windows y
comprobar el retorno a Winspiro es una validación aparte.

## Datos y límites

- Los doce parámetros identificados en A2 se conservan como resultados del
  equipo. FEV1/FVC y FEV3/FVC se expresan como fracción; BEV, en litros.
  No se recalculan FEV1, FET o PEF desde la curva experimental.
- Registros `10`: flujo con aritmética VB6 literal. `30`: incremento de
  volumen, no periodo de muestreo. `FF` y `06` no crean muestras de flujo cero.
- La vista en vivo cuenta pulsos de volumen con signo y usa el instante de
  recepción del host. No se supone 100 Hz ni un reloj fisiológico validado.
- Las curvas finales de presentación usan el modelo experimental
  `winspiro-fvc-drawing-v3-runtime-vt-experimental`, separado de la reconstrucción base
  y de los datos de adquisición. FV usa el paso corregido; VT recorta puntos
  iniciales, integra `dt=dV/Q` y agrega el punto final **(FET, FVC) medido**,
  tal como hace la rutina de dibujo desensamblada. No se estira el tiempo de
  todos los puntos ni se recalcula FEV1 para que coincida con la gráfica.
- El modelo se aplica al perfil observado con palabras FV de byte alto cero
  y banderas A2=8. La selección completa de formato interno de Winspiro
  no está trazada en su totalidad; ese límite consta en los metadatos.
  La conversión efectiva de bytes, escalas e índices sí coincide con las
  tres maniobras de jeringa de la base original de Winspiro 7.4.1. El catálogo de
  Winspiro confirma el origen ID16 como EVol, en mL. No es reproducción
  clínica validada.
  El segundo segmento A3 se conserva raw, sin inventar sus unidades.
- Se conservan las correcciones internas actuales del instrumento, cuya
  aplicación exacta está pendiente. NeumoFlow no añade BTPS, filtros ni
  factores de calibración CPFS. “Sin BTPS” identifica la ficha de prueba;
  no garantiza que el firmware haya desactivado sus correcciones internas.
- SVC espiratoria/inspiratoria se admite con el perfil y límites de [MIR SVC](mir-svc.md).
  MVV se admite con el perfil y límites de [MIR MVV](mir-mvv.md).
  No se aplica evaluación automática de calidad CPFS. El aviso
  experimental se conserva al reabrir, exportar e imprimir las pruebas.

## Reabrir las pruebas existentes

Después de actualizar y reiniciar NeumoFlow, abrí nuevamente el estudio.
El controlador genera ambas proyecciones a partir de los A2/A3 originales,
incluidos los estudios de la primera versión que aún no guardaban el modelo
de dibujo. El origen de volumen de VT se conserva y las curvas FV/VT no
comparten un canal temporal ficticio. La adquisición en vivo sigue mostrando
el reloj del host hasta finalizar y descargar la maniobra.

Esto no modifica las métricas, las muestras, los payloads ni los resultados
guardados. El sumario y el PDF usan las mismas proyecciones. Al exportar un
estudio anterior se conserva su contenido original; al importarlo en esta
versión se puede volver a generar la presentación desde esos payloads.
Las nuevas capturas también guardan el modelo y su procedencia.

Si faltan los payloads, no coincide su perfil, se editaron las métricas o las
banderas no corresponden al caso observado, se muestran las curvas guardadas
anteriormente. No se adivina una conversión para otros modelos.

## Protocolo implementado y trazabilidad

Secuencia observada: OUT vendor `00` → bulk32 de identidad; IN vendor `08`
→ registro de paso; polls IN `01` → registros de tres bytes; OUT `1B` →
ACK `04`; IN `A2` → longitud BE32 y bulk; IN `A3` → longitud BE32 y bulk.
Las consultas solicitan ocho bytes, pero las respuestas cortas de tres o
cuatro bytes son normales. En FVC no se envían comandos de calibración, firmware,
apagado ni escritura bulk. Un `04` antes de pedir parada se rechaza para
evitar descargar una maniobra anterior. Sin espiración no se solicitan A2/A3.

### Calibración y verificación con jeringa

Seleccionar MIR en Configuración → Espirómetro y abrir Calibración. Se reutilizan
la tabla, gráfica y ciclo de conexión del CPFS/D; el cálculo es propio de MIR.
Con turbina reutilizable y jeringa de 3 L:

1. Elegir **Ajustar calibración MIR (experimental)** e **Iniciar ajuste MIR**.
   Se respaldan los dos coeficientes anteriores en el registro y se ponen a
   cero para medir, como hace Winspiro. Mantener conectado el USB hasta terminar.
2. Hacer al menos tres recorridos completos por sentido: lentos, medios y
   rápidos, esperando cada volumen en la tabla. Deben cubrirse los cuatro
   rangos de flujo en ambos sentidos; variar la velocidad si falta cobertura.
3. En cuanto aparezca **Ajuste listo**, pulsá **Aplicar correcciones MIR**
   mientras la captura siga activa. El botón detiene la
   captura, escribe los valores propuestos y comprueba ambos por lectura.
   **Cancelar ajuste · restaurar anterior** detiene y restaura los coeficientes
   originales, también comprobándolos por lectura. Un error intenta lo mismo.
4. Volver al modo **Sólo verificar · conservar coeficientes** y medir nuevos
   recorridos de referencia. En este modo no se envían escrituras ni se ponen
   a cero los coeficientes. Repetir la lectura después de desconectar y
   reconectar el USB y comparar los volúmenes con Winspiro.

En modo de sólo verificación, la pantalla guía al operador con los recorridos
que faltan por sentido, los volúmenes fuera de 2,91–3,09 L, las duraciones
fuera de 0,5–6 s y la variación observada de flujo. También pide un recorrido
rápido con pico de 6–12 L/s. Al completar esos criterios en un marcador de
recorrido, el worker termina la adquisición y cierra el USB automáticamente;
no inicia un recorrido adicional. El resumen de banco queda como experimental
y no habilita ni certifica uso clínico.

En una sesión de banco el MiniSpir II respondió `04 00 00` espontáneamente
a los 79,6 s. Si aparece ese fin de captura, se guardan los recorridos
completos y, en modo ajuste, se restauran los coeficientes originales y se
comprueban por lectura. El motivo del cierre del equipo sigue por confirmar.

La fórmula nativa pondera el error de cada recorrido por el número de pulsos
observados en los rangos 0–0,99 / 1–2,99 / 3–5,99 / 6–10 L/s; calcula la media
por rango y finalmente promedia esos rangos. Reproduce exactamente **4,36 % y
4,02 %**, escritura **FE4CFE6E**, de la captura `calibracion1`. Se ignoran los
pulsos de un recorrido que no terminó en A1/A3. Un recorrido completo fuera
de ±15 % del objetivo o sin pulsos se descarta y se pide repetirlo; no aporta
a la propuesta ni a la cobertura. Se permiten hasta 20 intentos por sentido.
Al superar ese máximo sin completar la cobertura se cancela el ajuste y se
restaura el respaldo. La ventana de ±15 % coincide con el rango de volúmenes
fuera de 2,55–3,45 L documentado para Winspiro. El máximo de intentos y la
cobertura requerida pertenecen al flujo experimental MIR de NeumoFlow.

Se exige cobertura de cuatro rangos y ≥3 recorridos por sentido antes de
escribir, una condición propia de NeumoFlow. La coincidencia con una captura
no equivale a calibración clínica validada. Pico, duración y curva son una
previsualización experimental con reloj de entrega del host. Los pulsos del
sentido siguiente pueden llegar antes del marcador del recorrido que termina.
La gráfica conserva esos pulsos para el siguiente recorrido. Los volúmenes
de cada recorrido proceden de los marcadores del equipo. En el firmware
observado, el volumen final se informa al comenzar el movimiento de retorno.
Por eso la fila puede aparecer justo cuando empieza el sentido contrario.
No hace falta completar ese retorno para aplicar: los pulsos del recorrido
parcial no se suman al ajuste si no llega su propio marcador A1/A3.

En la sesión de banco `minispir-20261128T163545Z-e3bab6be.jsonl` se inició
brevemente el retorno después del último push para recibir su marcador; el
push completo se registró y el retorno parcial quedó fuera del cálculo. Se
aplicó y leyó `FE ED FE 00`, equivalente a **2,75 % espiratorio** y
**5,12 % inspiratorio** de corrección. Hubo tres recorridos aceptados por
sentido y cobertura de los cuatro rangos.

Secuencia de lectura: identidad → OUT `81` y polls `01` hasta FE/FD
(correcciones BE16 con signo /100), identidad → IN `87` (BTPS /1000).
Inicio nativo: identidad → OUT `86` → IN `08` (paso), polls `01`; OUT `1C`
al terminar. A1 indica volumen espirado y A3 inspirado, BE16 /100 L. En este
contexto A3 no es la descarga de curvas FVC. Para ajustar se añade identidad →
OUT `85` + bulk OUT de cuatro bytes (dos BE16 con signo), seguida de identidad
→ OUT `81` y comprobación FE/FD. Se guarda y sincroniza en disco el respaldo
antes de la primera escritura. Una cancelación o fallo restaura el original;
si el USB se desconectó y no se puede restaurar, se muestra un error explícito
con indicación de recuperar la calibración mediante Winspiro. El registro
conserva identidad y los bytes originales necesarios para investigar.

No se aplica BTPS ni calibración del CPFS/D. La sesión se registra
automáticamente en el JSONL MIR, con identidad, correcciones previas, BTPS
leído, respuestas, recorridos, propuestas, escrituras y lecturas de comprobación.
La ruta aparece como ayuda del estado al terminar. Las pruebas contrastan los
13 volúmenes con `CalibrationTest.VolumeTable` y el cálculo con los 1361 registros
originales, además de probar cancelación, fallos de escritura/restauración,
cierre USB y aislamiento del CPFS/D. El uso clínico continúa deshabilitado.

#### Resultado de banco del 28 de noviembre de 2026

La sesión `minispir-20261128T133214Z-84d42acd.jsonl` escribió y leyó
`FD E9 FE 7E` (−5,35 % espiratorio y −3,86 % inspiratorio en el equipo).
El registro del sistema confirmó la desconexión USB a las 10:34:16 y la
reconexión a las 10:34:21. La sesión de sólo lectura
`minispir-20261128T133427Z-206a9fb3.jsonl` recuperó los mismos coeficientes.

| Sentido | Recorridos | Promedio durante el ajuste, con coeficientes en cero | Promedio tras reconectar | Error individual tras reconectar |
| --- | ---: | ---: | ---: | ---: |
| Espiración | 3 | 3,147 L | 2,950 L | −2,67 % a −0,67 % |
| Inspiración | 4 | 3,080 L | 2,930 L | −5,33 % a +1,33 % |

El mayor desvío tras reconectar fue el de una inspiración lenta de 2,840 L
con pico aproximado de 0,48 L/s. Una segunda verificación de sólo lectura
registró 2,870 y 2,890 L en dos inspiraciones lentas.

Luego se repitió el ajuste: la sesión
`minispir-20261128T150251Z-f696ebab.jsonl` escribió `FE 86 FE 46`, con
lectura comprobada, equivalente a −3,78 % espiratorio y −4,42 % inspiratorio
en la codificación del equipo. La verificación siguiente leyó esos mismos
valores. En su primera serie hubo 3 recorridos por sentido: espiración media
2,990 L e inspiración 2,937 L.

Una segunda serie de verificación con los mismos coeficientes registró seis
espiraciones con media de 3,028 L (rango 2,990–3,050 L) y siete inspiraciones
con media de 2,944 L (rango 2,880–3,060 L). La dispersión inspiratoria mayor
se concentra en un recorrido de 2,880 L; los otros seis quedaron entre 2,910
y 3,060 L. Coeficientes leídos: espiración −3,78 %, inspiración −4,42 %.

Con las correcciones `−2,75 % / −5,12 %` se hicieron cinco FVC de banco con
jeringa, guardadas en `minispir-20261128T190543Z-10144757.jsonl`. A2 informó
FVC de 3,14; 3,14; 3,09; 3,12 y 3,05 L. Frente a los 3,08 L BTPS que MIR
indica para una jeringa de 3 L, todas quedan dentro de ±3 % (máximo desvío
1,95 %). FEV1 y PEF variaron mucho, incluyendo FEV1=0 en las maniobras lentas;
esos parámetros de una jeringa no representan resultados clínicos.

Winspiro mostró las magnitudes de los coeficientes guardados al abrir su
pantalla de calibración (5,35 % y 3,86 %). Las tres filas completas por sentido
de su prueba lenta dieron 3,143 L de promedio espiratorio y 3,103 L de
promedio inspiratorio. Una captura USB anterior del mismo procedimiento
muestra que Winspiro escribe coeficientes cero al iniciar el test. El cuadro
de Winspiro confirmó que al terminar por inactividad los reinició a cero.
Una verificación posterior en NeumoFlow leyó ambos en cero y dio tres
maniobras lentas por sentido. Espiración: 3,130 y 3,140 L, promedio 3,135 L.
Inspiración: 3,100, 3,030 y 3,070 L, promedio 3,067 L. Esos resultados son
próximos a la prueba lenta de Winspiro con coeficientes en cero. La diferencia
observada con los coeficientes aplicados no se reprodujo en esta serie.

Cada conexión crea un JSONL en `mir-captures` dentro del directorio de datos
de NeumoFlow (`~/.local/share/espirometro` en Linux sin `XDG_DATA_HOME`,
`%LOCALAPPDATA%/Espirometro` en Windows). Contiene comandos, respuestas,
tiempos del host, identidad y payloads originales. El nombre del registro
también se guarda en los metadatos del estudio; los bloques A2/A3 y hashes
viajan dentro de `.espiro`. El registro no se borra al fallar una captura.

Fuentes reproducibles: `tests/fixtures/mir_minispir_ii_19.json` contiene las
tres series de jeringa con hashes y frames de origen. La investigación
completa permanece en el repositorio vecino `espirometro/MIR/protocolo`.
`test_mir_protocol.py` contrasta métricas y formatos; `test_mir_driver.py`
prueba la secuencia completa, reloj no periódico, errores, liberación USB,
persistencia/exportación y aviso experimental en pantalla/informe.
`test_mir_drawing.py` añade siete capturas reales, recorte/límites/cierre
medido, origen, reapertura, exportación y preservación de la base. Las cuatro
capturas nuevas están en `tests/fixtures/mir_neumoflow_20261128.json`.
`test_mir_stored_curves.py` compara las tres curvas originales guardadas
por Winspiro: 288 bytes, escalas, índices y 36 valores de parámetros. La
referencia de presentación aplica la transcripción estática a los BYTE
originales; no se presenta como ejecución ni captura del OCX de Winspiro.

El cotejo adicional de las tres FVC del 28/11/2026 con la base actual de
Winspiro identificó unívocamente las maniobras 2853–2855: coinciden los 251
bytes de curvas guardados, las escalas, los índices y las 36 métricas.
La presentación de NeumoFlow coincide punto a punto con la transcripción
estática aplicada a esos arrays: 187 puntos FV y 181 puntos VT. Esto sigue
siendo un cotejo con la transcripción; no observa las llamadas del OCX.
La evidencia está en `tests/fixtures/mir_winspiro_stored_20261128.json` y
se incluye en `test_mir_stored_curves.py`.

En estas tres pruebas, `Trials.RecordQuality` coincide con los 16 bits de
la palabra 5 de A2. Winspiro guardó `QStandard=1` y códigos `NNYY`, `NNNN`,
`NNYY`. La interpretación completa de sus perfiles y su selección todavía
está pendiente. No se usa el nombre de la columna `Acceptable` para inferir
aprobación: en estas filas vale 1 cuando hay avisos y 0 cuando no los hay.

La captura posterior `winspiro-teechart.jsonl` observó realmente 318 llamadas
a la entrada COM de TeeChart y sus 318 retornos satisfactorios (HRESULT=0).
Cinco dibujos FV se emparejaron de forma única con las curvas originales:
308 puntos de maniobra coinciden con NeumoFlow a 12 decimales (error máximo
absoluto de coordenadas: 4,45e-15); diez llamadas adicionales agregan el
origen y el cierre `(0,0)`. La pantalla observada llama a otra rutina del EXE:
sitios VA `0x27cf92d`, `0x27d0209` y `0x27d0411`. Este cotejo es de llamadas
reales a TeeChart para FV, sin afirmar identidad del rasterizado. No se
observó dibujo VT en esa ejecución. La regresión conserva los argumentos y
retornos en `tests/fixtures/mir_winspiro_runtime_fv_20261129.json`.

### Corrección V-t contrastada con ejecución real (29/11/2026)

`winspiro-teechart-vt_2.jsonl` capturó 599 llamadas y sus 599 retornos
satisfactorios a TeeChart. Se aislaron y emparejaron las tres curvas VT:
63, 62 y 62 llamadas, incluidos el origen y dos cierres `(FET,FVC)` por
curva. Los 187 puntos coinciden con el modelo v3 a 12 decimales; el error
máximo absoluto fue 1,12e-16. La evidencia se conserva en
`tests/fixtures/mir_winspiro_runtime_vt_20261129.json`.

Esta captura refutó un detalle de la transcripción v2: la guarda en
`0x2602b39` compara el final con el índice inicial que se restaura desde
`[ebp-0x90]` en `0x2602f90`, no con el índice de cada iteración. El modelo
anterior descartaba prematuramente los últimos puntos. El modelo v3
corrige esa guarda y conserva los dos cierres cuando se alcanza el cero
final. Los arrays VT esperados de las antiguas fixtures estáticas quedan
como evidencia histórica superada; la referencia de regresión VT pasa a
ser la captura real, sin regenerar expectativas con el código probado.
Las métricas A2, los payloads, las muestras y el procedimiento CPFS/D se
conservan. Reabrir una prueba MIR con payloads compatibles permite generar
la presentación corregida. Este cotejo valida las coordenadas observadas
en estas tres pruebas; la calidad automática completa sigue pendiente.

### Avisos automáticos de calidad MIR

NeumoFlow muestra los cuatro avisos del perfil observado de Winspiro 7.4.1
`QStandard=1`: repetir e iniciar más rápido, repetir sin toser, espirar
durante más tiempo y expulsar todo el aire. Se calculan desde la palabra 5
de A2 y la edad en la fecha del estudio; no se infieren desde las curvas
comprimidas ni desde el reloj de recepción USB.

La base de Winspiro identifica el equipo de estas pruebas como
`ID_DeviceType=194` (`C2`). El evaluador `0x2626270` selecciona el perfil
legacy 1 en esta familia de banderas; la comprobación de tipo en
`0x26272e9` reserva la variante 2 para `D2`. Se admite sólo la familia de
16 bits observada (`word & 0x3000 == 0x3000`). Familia desconocida, edad
ausente o A2 inválido producen «Calidad MIR pendiente».

Reglas transcritas de la rama `0x26268ea` (máscaras sobre A2 word 5):

| Aviso | Condición |
|---|---|
| Iniciar más rápido | No están presentes ambos bits `0x80` y `0x40` |
| Repetir sin toser | Falta `0x20` |
| Espirar más tiempo, edad ≥14 | No está presente ninguno de `0x800` y `0x10` |
| Espirar más tiempo, edad <14 | No está presente ninguno de `0x8000` y `0x800` |
| Expulsar todo el aire | Falta `0x8` |

Los textos proceden de `MsgLabels_ENG`, IDs 9–12, seleccionados por el
helper `0x26288a0`. Un aviso de repetir sin toser es la instrucción del
perfil; no establece el instante de una tos ni confirma clínicamente un
artefacto. Se conserva en `mir_quality` el código binario, el código Y/N,
la edad, el perfil y la procedencia. Las tres FVC originales reproducen
`NNYY`, `NNNN`, `NNYY` exactamente. «Sin avisos» significa ausencia de
avisos de este perfil observado, sin asignar un grado ATS/ERS.

La tabla evalúa también las pruebas anteriores al reabrirlas, a partir de
A2 y de la fecha del estudio, sin sobrescribir sus registros. Las nuevas
capturas guardan la evaluación, que viaja con la exportación. El sumario
y el informe incluyen los avisos de las maniobras incluidas. El perfil
CPFS/D y su evaluación de artefactos permanecen separados. En esta etapa
histórica MIR estaba restringido a pruebas de banco con jeringa. Otros perfiles de Winspiro,
la detección temporal de artefactos y la gradación clínica completa no se
presentan como implementados.

`tests/test_mir_quality.py` contrasta los códigos originales, los bits y el
umbral de edad, datos ausentes, aislamiento de otros controladores,
persistencia, reapertura, exportación e inclusión de avisos en el informe.

### BTPS y correcciones: política de resultados y auditoría

El manual MIR rev.1.9, páginas 5–6, documenta un factor espiratorio 1,026
y conversión inspiratoria automática dependiente de temperatura. Por ello
los resultados FVC de la jeringa en la prueba FVC normal no se comparan
directamente con 3,000 L: el ejemplo del fabricante espera 3,08 L. Este
factor es una referencia documental, no un multiplicador adicional de
NeumoFlow. La marca de ficha «jeringa/sin BTPS» afecta al procesamiento
del host y no demuestra que el MiniSpir haya desactivado su BTPS interno.

Las seis capturas FVC del 28/11, tres de cada programa, usan la misma
secuencia básica (identidad, inicio `08`, lectura `01`, parada `1B`,
descarga A2/A3), sin escrituras `85` ni selección USB de «paciente» frente
a «jeringa» durante esas maniobras. En la primera captura Winspiro aparece
además una parada `1C` anterior a la captura completa. Este resultado se
limita al tráfico registrado; no afirma que no exista otro comando en
el firmware. Las 36 métricas A2 contrastadas con la base Winspiro se
conservan directamente, sin aplicar factores ambientales o de calibración
del host. Cada nueva decodificación incluye esta política en
`mir.measurement_policy`, versión `mir-device-results-pass-through-v1`.

Para auditar el equipo sin modificar coeficientes:

```bash
python tools/mir_read_conditions.py --output /tmp/mir-condiciones.json
```

Cerrar Winspiro y liberar el USB de VirtualBox antes de esa lectura. La
herramienta usa únicamente identidad, `81`/lectura de FE y FD, e `IN 87`,
con identificación posterior; no inicia FVC, calibración ni escritura
`85`. Conserva coeficientes BE16 con signo, porcentajes, bytes originales,
identidad y factor informado por `87`; el detalle de transporte queda en
el archivo hermano `.usb.jsonl`. El factor `87` permanece identificado
como valor informado, sin atribuirle una dirección por inferencia ni
multiplicar con él los resultados A2.

La auditoría USB real del 29/11/2026 identificó MiniSpir II 1.9, serie
`C07416`, y leyó `FE ED FE 00`: −2,75 % espiratorio y −5,12 % inspiratorio.
Coincide con los coeficientes de la última verificación física anterior,
confirmando su persistencia en el equipo. `IN87` respondió `87 04 36`,
factor informado 1,078. Se registraron únicamente comandos `00,81,00,00`
y consultas `01,01,87`, sin escrituras ni inicio de maniobra. La sesión
cerró correctamente. La identidad, respuestas y hashes quedan en
`tests/fixtures/mir_conditions_20261129.json`, con replay independiente.
Esta lectura confirma valores y persistencia; todavía no aísla en firmware
el efecto de cada coeficiente sobre cada parámetro ni asigna una dirección
al factor `87` por comparación con el BTPS espiratorio del manual.
En esa etapa el acceso paciente seguía bloqueado. El modo de validación
del 01/12 se describe al inicio; no convierte las pruebas de banco en estudios
clínicos. `test_mir_conditions.py` comprueba lectura acotada, signos,
rechazo durante captura, respuestas inválidas y ausencia de reaplicación
de factores sobre las métricas originales.

Fuente del fabricante:
[MiniSpir User Manual rev.1.9](https://spirometry.com/media/spirometry-wp-content/uploads/2021/05/MiniSpir_EN_rev.1.9.pdf).

### Aislamiento por parámetro e IN87: alcance comprobado

El seguimiento estático del ejecutable identificado por SHA-256
`18c0549ed1e6f186b3337f8f7aea00f2a46cd5e267cd3203eea1ab4d825663fe`
permite precisar la función de `87` **en el host**. La rutina `0x24f6990`
comprueba la etiqueta en `0x24f6a39`, arma la palabra BE16 y multiplica
por la constante double `0,001` situada en `0x4029b8`. Guarda el factor
en el campo `+0x64`. El receptor USB llama a ese decodificador en
`0x24eef5b` y emite el evento `0x1d` en `0x24eefbf`.
El manejador `clsComInterface_OnBTPSReceived`, `0x2d5b3d0`, convierte
el double a texto y lo muestra en la pantalla de calibración. En estas
rutinas no se multiplican FVC, FEV1, PEF ni los restantes resultados A2.
La búsqueda del campo dentro de `0x24df000..0x2503000` encontró su
escritura y devolución en el decodificador; esta búsqueda acotada no
demuestra ausencia de usos en todo el programa o en el firmware.

Esto confirma que `87 04 36` informa `1,078` como BTPS a la interfaz.
No demuestra qué dirección o parámetros corrige internamente ese factor,
ni que sea el factor espiratorio fijo `1,026` del manual. No debe usarse
como multiplicador general. El informe y los fragmentos de ensamblador
de esta investigación se conservan en `tmp/mir-btps/in87-host-trace.json`
y sus archivos hermanos; son artefactos locales de investigación.

El aislamiento comprobado de NeumoFlow es el siguiente (índices A2 desde
cero; divisores para las unidades internas de la aplicación):

| Parámetro | Palabra A2 | Divisor | Procesamiento adicional del host |
| --- | ---: | ---: | --- |
| FVC | 7 | 100 | Ninguno |
| FEV1 | 8 | 100 | Ninguno |
| PEF | 9 | 100 | Ninguno |
| FEF75 | 10 | 100 | Ninguno |
| FEF25–75 | 11 | 100 | Ninguno |
| FET | 12 | 100 | Ninguno |
| FEV1/FVC | 16 | 1000 | Ninguno; se conserva la razón del equipo |
| FEF25 | 20 | 100 | Ninguno |
| FEF50 | 21 | 100 | Ninguno |
| EVol | 22 | 1000 | Ninguno |
| FEV3 | 35 | 100 | Ninguno |
| FEV3/FVC | 36 | 1000 | Ninguno; se conserva la razón del equipo |

Además del cotejo de 36 valores con la base Winspiro, la regresión modifica
una sola palabra por vez en cada una de las tres maniobras: únicamente
cambia su métrica correspondiente y se conservan las otras once y A3.
Es una prueba controlada del host; no mide la sensibilidad del firmware
a los coeficientes FE/FD o a temperatura.

Para cerrar esa parte física hace falta un ensayo con entrada controlada:

1. Respaldar identidad y FE/FD mediante la auditoría de lectura. Registrar
   también temperatura, `87`, A2 y A3 en cada condición.
2. Reproducir el mismo perfil de flujo con un generador o banco controlado,
   manteniendo temperatura y montaje. Medir una condición de referencia y
   cambiar solamente el coeficiente espiratorio; restaurarlo y comprobar
   la lectura antes de cambiar solamente el inspiratorio. Los valores de
   ensayo deben estar definidos antes de escribir en el equipo.
3. Comparar las doce métricas por separado, incluidos FET y las razones.
   Registrar repetibilidad del banco y error de cuantización; no atribuir
   al coeficiente una diferencia que pueda explicar la entrada variable.
4. Conservar coeficientes y perfil de entrada mientras cambia únicamente
   la temperatura dentro del rango del fabricante. Contrastar `87` con
   los resultados espiratorios e inspiratorios. La rama inspiratoria A2
   requiere confirmar su formato antes de concluir sobre su sensibilidad.
5. Restaurar y releer los coeficientes originales, reconectar y verificar
   su persistencia. Comparar con Winspiro utilizando la misma entrada.

La jeringa manual sirve para verificar volumen y repetibilidad de volumen;
dos desplazamientos manuales independientes no aíslan el efecto sobre
PEF, FEV1 o FET. Las capturas disponibles no contienen ese ensayo con una
entrada repetida y un único factor cambiado. Por tanto, el recorrido del
host queda documentado, pero la validación completa del modo paciente
continúa pendiente. En esta investigación no se escribieron coeficientes
ni se inició una captura USB.

### Vista previa VT durante FVC

La vista en vivo MIR estima el tiempo de cada pulso como `abs(ΔV/Q)`,
utilizando el incremento de volumen firmado y el flujo del registro `10`.
Así la pendiente volumen–tiempo responde al flujo recibido y no al ritmo
casi constante de las consultas USB. Empieza en el origen y conserva los
puntos anteriores al llegar nuevos registros; no normaliza la curva a una
FVC o FET todavía desconocida. Un flujo cero no aporta una duración medida
ni crea una pausa artificial. Esta estimación tampoco recupera pausas sin
registros ni elimina la latencia de entrega USB.

La interfaz identifica la VT como estimada en vivo. Al finalizar mantiene
la reconstrucción A2/A3 existente y las métricas originales del equipo.
Los timestamps de entrega, muestras crudas y `acq_curve` guardada siguen
conservándose; la política de vista previa se registra en
`mir.live_preview`. No se cambia el reloj de adquisición, los límites del
worker, la calibración MIR ni el controlador CPFS/D. Por eso todavía puede
haber una diferencia entre la vista previa y la curva final.

`test_mir_driver` verifica flujo variable con entrega USB uniforme, demora
USB artificial, estabilidad de prefijos, ceros, inversión de sentido y
replay de las tres capturas reales, con conservación de A2/A3 y métricas.

### Replay independiente de Winspiro: 30/11/2026

La captura `winspiro-fvc-validacion-01.pcapng` (SHA-256
`7bcffb4285a91a40de0e4089679edc9a34d188b87f1f3ba435438e5b3578a5d4`)
contiene una FVC del MiniSpir II 1.9 C07416, bus 1/dirección 19. Los bloques
A2 y A3 completan en los frames 1384 y 1388. La base copiada cerrada tiene
SHA-256 `968f37bb1f131d6cb62fb64c9026e7796548278d42dae8927f07d1a241eddfd6`;
la asociación por FVC/FEV1/FET/EVol es única: Trial 2856 del 30/11/2026.

El controlador real de NeumoFlow consume offline las 639 operaciones vendor
registradas, con sus respuestas y confirmación de parada originales. No se
abre hardware ni se altera la base de pacientes. Se obtienen 103 muestras
vivas. Coinciden los doce parámetros con Winspiro: FVC 3,10 L, FEV1 2,22 L,
PEF 2,51 L/s, FET 2,85 s, FEV1/FVC 71,6 %, EVol 120 mL y los restantes
FEF y FEV3. No se reaplican BTPS ni coeficientes en el host.

Coinciden los 92 valores de curva almacenados: 62 del segmento FV y 30 del
segundo segmento, con paso 0,05 L, amplitud 0,0627 e índices de origen. La
proyección final actual produce 62 puntos FV y 62 VT con cierre (2,85 s,
3,10 L). Es la aplicación del modelo de dibujo previamente contrastado con
llamadas reales TeeChart; esta captura nueva no incluye instrumentación
AddXY y no demuestra por sí sola igualdad de cada llamada gráfica nueva.
Tampoco se compara el tiempo de las interfaces reales: el replay utiliza
un reloj host simulado. La exactitud física y el modo paciente siguen siendo
validaciones diferentes.

Evidencia repetible: `tests/fixtures/mir_winspiro_validation_20261130.json` y
`tests/test_mir_validation_20261130.py`. Informes locales:
`tmp/mir-validacion-20261130/comparacion-neumoflow.json`,
`resultado-neumoflow.json` y
`tmp/mir-validacion-20261130-base/comparacion.json`.

### Corrección A3 con inspiración: 01/12/2026

La primera maniobra con inspiración antes/después de la espiración reveló
que el decodificador omitía A2[59]. La descarga A3 era completa: 402 bytes,
201 palabras = 75 espiratorias (A2[58]) + 75 inspiratorias (A2[59]) + 51 del
segmento VT (A2[56]). La división ahora sigue EXP/INSP/VT, acepta solamente
la longitud total exacta y conserva cada segmento y el bloque original.
Las capturas anteriores tienen A2[59]=0 y mantienen su comportamiento.

El replay estricto del JSONL real recupera FVC 3,75 L, FEV1 2,86 L, PEF
7,12 L/s, FET 5,07 s y EVol 50 mL. No hay cotejo independiente con Winspiro
para esta maniobra: la correspondencia de límites de segmentos se apoya
en los contadores de A2 y el bloque observado. La inspiración queda raw,
sin afirmar una representación inspiratoria validada. La presentación
final espiratoria vuelve a funcionar sin incluir puntos INSP dentro de VT.

El registro indica `mode=syringe`: este ensayo aún no prueba la auditoría
previa de modo paciente. El caso se conserva en
`tests/fixtures/mir_inspiration_20261201.json` y se reproduce mediante
`tests/test_mir_inspiration.py`, incluyendo rechazo de descargas incompletas.
Se generó `tmp/mir-recuperacion-20261201.json` sin modificar la base original.

### Origen visible de VT (01/12/2026)

El video de Winspiro `Videocaptura de pantalla_20261201_150248.webm` muestra
una VT visualmente continua desde el origen. Esa observación no permite
atribuir un hueco de NeumoFlow a un comportamiento visual de Winspiro.
La comparación previa de llamadas nativas sigue siendo una comparación de
coordenadas internas, no una garantía de igualdad de todos los detalles de
presentación del componente gráfico.

La presentación MIR de NeumoFlow ahora antepone un ancla visual `(0,0)`
cuando su VT nativa comienza en `(0,EVol)` con EVol positivo. Se identifica
como `+vt-origin-anchor-v1` en `DisplayCurves.model`. El ancla es un punto de
presentación: no representa una muestra adquirida ni una reconstrucción del
tiempo anterior a T0. No se desplazan tiempos, no se resta EVol, no se cambian
las métricas A2 ni la transcripción nativa conservada en `mir.drawing`.
La misma proyección se usa en FVC, sumario y salida de informes. Si EVol ya es
cero no se duplica el origen. La vista previa en vivo ya arranca en `(0,0)`.

La regresión del registro real de las 14:54 usa EVol 0,050 L y cierre
(3,40 s; 3,70 L). Comprueba que el único cambio de presentación sea el ancla,
que se conserven todos los puntos posteriores y que las 187 llamadas VT de
la evidencia anterior sigan coincidiendo con el modelo nativo subyacente.
Esto corrige la continuidad al origen; no constituye una nueva validación
punto a punto del video de Winspiro, para el que no se aportó captura USB.

### Rama inspiratoria FV: presentación experimental (01/12/2026)

Las capturas que incluyen A2[59] positivo ahora muestran la inspiración
al finalizar y al reabrir el estudio. No es necesario volver a medir cuando
los bloques A2/A3 completos ya están guardados. La maniobra de las 14:54
contiene 75 puntos inspiratorios y puede reabrirse para comprobarlo.

La transcripción estática de PlotFvcVTtPre separa la rama en `0x2597b79`.
En `0x2597e3a` resta el paso de volumen original a la posición acumulada;
en `0x2597e97..0x2597e9c` calcula `-BYTE * ampliFlusso`. Se usa la misma
amplitud del encabezado y **no** se aplica a inspiración el ajuste de paso
espiratorio ni una segunda corrección BTPS. Se conservan todos los puntos;
no se fuerza el volumen final a cero ni se infiere FIVC desde el gráfico.

El modelo agrega `+insp-static-v1`. Mantiene separadas las proyecciones
`flow_volume_expiration` y `flow_volume_inspiration`, además de su secuencia
conjunta; VT sigue usando únicamente la rama espiratoria. El visor agrega
un ancla FV `(0,0)` al representar un bucle con inspiración, identificada
por `+fv-origin-anchor-v1`. Los formatos inspiratorios fuera de BYTE se
conservan raw y no reciben una proyección inventada.

El replay del registro de 402 bytes conserva los 75+75+51 valores originales,
FVC 3,75 L, FEV1 2,86 L, PEF 7,12 L/s y FET 5,07 s. La prueba verifica que
la inspiración tenga flujo negativo, use el paso original y no cambie VT.
La interfaz, reapertura y selección para el sumario utilizan esa misma
proyección. El informe usa el mecanismo compartido de presentación.

La evidencia estática y sus límites están en
`tmp/mir-inspiracion-20261201/evidencia.json`. Para validar coincidencia
punto a punto sigue haciendo falta una captura Winspiro con INSP positivo,
su base cerrada y las llamadas TeeChart de esa maniobra guardada. El script
TeeChart ya preparado captura todas las llamadas AddXY; no es necesario
volver a instrumentar indiscriminadamente el proceso ni repetir la maniobra
si Winspiro ya la tiene guardada. Hasta ese contraste, la inspiración se
identifica como `experimental-static-projection`, sin ampliar la liberación clínica.

### Nueva captura Winspiro con inspiración previa: 01/12/2026

`fvc con inspioracion.pcapng` (SHA-256
`d29be60b7f1fb40383dea1268ccfaec7c9897da95719ed0537284e4e2285418f`)
se asocia únicamente con Trial 2859 en la base nueva. Los doce parámetros
coinciden: FVC 3,95 L, FEV1 3,08 L, PEF 7,50 L/s y FET 4,59 s, entre otros.
Los 125 valores de curva coinciden íntegramente, con INSPStart=VTStart=79:
79 EXP + 0 INSP + 46 VT. El vivo contiene 109 registros negativos seguidos
de 131 positivos, sin nueva inspiración tras la espiración. El operador
confirmó que no volvió a inspirar al terminar. La ausencia de rama INSP
final coincide en firmware, base Winspiro y NeumoFlow; no valida ni refuta
la proyección inspiratoria nueva, porque no hay puntos finales INSP.

El replay estricto consume las 903 operaciones vendor capturadas, sin
modificar equipo ni base. Fixture y prueba:
`mir_winspiro_initial_inspiration_20261201.json` y
`test_mir_winspiro_inspiration.py`. Informes locales:
`tmp/mir-winspiro-inspiracion-20261201/comparacion-neumoflow.json` y `base/`.
El lector offline externo y el comparador de base se actualizaron para
contar EXP+INSP+VT y comprobar VTStart=nEXP+nINSP; también conservan los
casos previos sin INSP.

### Winspiro con inspiración final confirmada: 01/12/2026

`fvc con inspioracion2.pcapng` (SHA-256
`522dc3b0bbb163b6667d7517ff26230136adfd2f1c4ef8f964ff48bd117b54c0`)
se asocia únicamente a Trial 2860. A3 contiene 398 bytes, 199 palabras:
77 EXP + 84 INSP + 38 VT. Los 199 valores coinciden con CurvePoints de
Winspiro, junto con paso 0,05, amplitud 0,0627, INSPStart=77 y VTStart=161.
Así queda contrastado el mapeo de las tres regiones también con una base
real Winspiro que contiene inspiración final, además de la captura NeumoFlow.

Los doce parámetros coinciden: FVC 3,85 L, FEV1 3,06 L, PEF 7,85 L/s y
FET 3,75 s entre ellos. El replay estricto consume las 1060 operaciones
vendor. A3 llegó en dos completions bulk (256+142 bytes); se reensambla
sin cambiar el bloque lógico. El transporte simulado de la regresión ahora
reproduce también esa fragmentación, igual que el transporte real.

Los 84 puntos inspiratorios se proyectan usando los bytes, índices y escalas
independientes de la base Winspiro y la fórmula estática documentada. El
extremo resulta en -0,35 L y no se fuerza a cero. La VT espiratoria y todas
las métricas A2 se conservan. El visor contiene 162 puntos FV contando el
ancla de presentación. Esto valida los datos almacenados, sus regiones y
la aplicación de la fórmula; no agrega observación runtime de las llamadas
AddXY de esta nueva maniobra ni certifica precisión clínica.

Regresión: `mir_winspiro_final_inspiration_20261201.json` y
`test_mir_winspiro_inspiration.py`. Evidencia y reproducción visible:
`tmp/mir-winspiro-inspiracion2-20261201/comparacion-neumoflow.json`,
`base/comparacion.json` y `bucle-neumoflow.png`. Se mantuvieron intactos el
PCAP original, la base y el dispositivo.

## Descarga A3 con longitud discordante (01/12/2026, 18:11)

El registro `minispir-20261201T211143Z-75d60661.jsonl` contiene A2 completo
con 77 puntos EXP, 78 INSP y 37 VT: el formato observado exigiría 384 bytes.
La respuesta A3 anuncia 385. El controlador anterior rechazaba la longitud
impar antes de leer bulk; **no se capturó A3**, por lo que se desconoce el
contenido y el significado del byte adicional. La evidencia A2/cabecera y
el hash del registro están en `tests/fixtures/mir_a3_length_20261201.json`.

La descarga ahora admite una longitud anunciada impar dentro del límite
existente y lee sus bytes antes de interpretar el formato. El códec completo
sigue exigiendo igualdad exacta con las cantidades A2. No elimina ni añade
bytes para ajustar un formato desconocido. Si A3 no se puede interpretar,
conserva las métricas A2 del perfil soportado y las muestras de adquisición,
guarda A3 sin modificar y señala que no hay curvas finales disponibles.
No presenta la adquisición provisional como curva final. El operador recibe
un aviso para repetir. La revisión manual no destilda los valores guardados.

Si la transferencia queda incompleta, conserva también el fragmento recibido,
la longitud anunciada y el motivo; exige reconectar antes de otra captura
para evitar reutilizar una conexión con bytes pendientes. A2 inválido o una
parada sin confirmación siguen siendo errores que impiden guardar resultados.
Los casos de bulk de 385 bytes y de lectura corta se prueban con datos
**sintéticos**: aún falta una nueva captura física para conocer el A3 real de
esta discrepancia. No se ha establecido una nueva codificación de curvas.

### Fallo USB al consultar la cabecera A3 (02/12/2026)

Si la consulta de cabecera A3 falla por timeout o desconexión después de
descargar A2, se conservan las métricas A2 y la adquisición original, sin
presentar curvas finales. La procedencia de esa descarga identifica A3 y no
reutiliza la cabecera ni la longitud de A2. Como se desconoce el estado de
la transferencia, se exige reconectar antes de otra captura.

La regresión simula ambos fallos y comprueba resultados, procedencia,
ausencia de curvas y bloqueo de otra maniobra. No sustituye la nueva captura
física pendiente de la discrepancia de 385 bytes.

### Registro físico integrado recuperado (01/12/2026, 18:24)

La revisión del 02/12 encontró el registro posterior
`minispir-20261201T212426Z-2713b305.jsonl`. Contiene en una única sesión
la identidad, auditoría de condiciones, inicio en `mode=patient`, parada
confirmada y descarga completa A2/A3. No se conoce una entrada de banco
controlada asociada ni se dispone de cotejo Winspiro para esta maniobra.

La regresión reproduce estrictamente sus 669 operaciones USB, sin combinar
sesiones de fechas diferentes. Conserva FVC 3,72 L, FEV1 3,00 L, PEF
6,83 L/s y FET 3,40 s. A3 contiene 360 bytes: 74 EXP + 71 INSP + 35 VT.
La lectura previa informa correcciones −3,48 % / −4,00 % e IN87=1,082.
No hubo escritura de calibración. La presentación incluye inspiración y
cierre VT (3,40 s; 3,72 L), sin convertir esa reconstrucción en validación
independiente de cada punto.

La evidencia se conserva como extracción exclusivamente de protocolo con
hash del registro original en `tests/fixtures/mir_patient_20261201.json`;
`test_mir_patient.py` reproduce el recorrido real. Este registro comprueba
la integración física, pero no explica la longitud A3=385 de la maniobra
anterior ni cambia el estado de liberación clínica.

El 02/12 una nueva consulta física de sólo lectura confirmó la identidad
C07416/1.9 y los mismos coeficientes `FE A4 FE 70`, con IN87=1,068.
No se inició una maniobra ni se modificó la calibración en esa consulta.

### Nueva captura física con inspiración final (02/12/2026, 12:39)

El registro `minispir-20261202T153909Z-b51f4494.jsonl` completa el recorrido
de modo paciente con lectura previa de condiciones, parada confirmada,
A2 de 120 bytes y A3 de 372 bytes. La cabecera anuncia exactamente 372,
igual a 2 × (74 EXP + 75 INSP + 37 VT). No se reproduce la discrepancia
de 385 bytes de la maniobra del 01/12; ese caso permanece sin explicación.

Se conservan FVC 3,69 L, FEV1 2,91 L, PEF 6,40 L/s y FET 3,61 s.
La lectura previa informa coeficientes `FE A4 FE 70` e IN87=1,092; no se
escribió calibración. La proyección incluye rama inspiratoria negativa y
cierre VT (3,61 s; 3,69 L).

`tests/fixtures/mir_patient_20261202.json` conserva las 722 operaciones
de protocolo y el hash del registro original, sin datos de la ficha.
`test_mir_patient.py` comprueba el replay estricto, cantidades, longitud
anunciada y recibida, condiciones, resultados, presentación, persistencia
y exportación `.espiro`. Los valores esperados proceden de este mismo
registro NeumoFlow: no son un cotejo independiente con Winspiro ni una
validación clínica de métricas o curvas.

### Contraste independiente Winspiro del 02/12/2026

`captura_fvc.pcapng` (SHA-256
`2be88dd3660f954a248b894a9be611ddcb977016d3a86ff3a153b61befce84cc`)
contiene una FVC con inspiración final del MiniSpir II 1.9, bus 1/dirección 2.
La base cerrada suministrada tiene SHA-256
`be4e1e4a987790cd6298d065922d6744f8652d1a185bec42b727bbfa87d7e538`.
La asociación por FVC, FEV1, FET y EVol identifica únicamente Trial 2866
del 02/12. Se consultaron identificadores, parámetros y curvas de esa
maniobra sobre una copia privada de sólo lectura, sin conservar datos de
la ficha en el fixture. Los originales permanecieron intactos.

El controlador NeumoFlow reproduce estrictamente las 1187 operaciones
vendor y bulk seleccionadas del registro. Coinciden los doce parámetros
con la base y con los valores visibles en la captura de pantalla aportada:
FVC 3,62 L, FEV1 2,85 L, PEF 6,02 L/s, FET 3,68 s, FEV1/FVC 78,7 %,
EVol 100 mL y los FEF/FEV3 restantes. La imagen se usa sólo como cotejo
visual de valores y forma general; no proporciona coordenadas AddXY.

A3 anuncia y entrega 376 bytes, en dos completions bulk de 256 + 120.
Coinciden los 188 valores de CurvePoints: 72 EXP + 78 INSP + 38 VT.
También coinciden paso 0,05, amplitud 0,0627, INSPStart=72 y VTStart=150.
La presentación genera 151 puntos FV contando el ancla y 73 VT, con
cierre (3,68 s; 3,62 L). El extremo inspiratorio proyectado es −0,28 L;
se conserva sin forzarlo a cero. La fórmula inspiratoria continúa sustentada
en la transcripción estática y en datos de entrada independientes de la
base: este contraste no agrega una traza runtime de sus llamadas gráficas.

Fixture y regresión: `tests/fixtures/mir_winspiro_20261202.json` y
`tests/test_mir_winspiro_20261202.py`. Las 100 pruebas específicas MIR
pasan tras incorporar esta captura. Evidencia local en
`tmp/mir-winspiro-20261202/`: `base/comparacion.json`,
`comparacion-neumoflow.json`, `resultado-neumoflow.json`,
`usb-export/` y `curvas-neumoflow.png`.

Las dos capturas físicas del 02/12 (NeumoFlow y Winspiro) completaron
descargas pares acordes a sus propios contadores. No reproducen ni explican
la longitud impar 385 del 01/12. El resguardo de resultados A2 y bytes A3
ante un formato desconocido permanece activo. El contraste tampoco amplía
la liberación clínica ni valida punto a punto otros formatos de dispositivo.

### Contraste visual con video e inspiración máxima (02/12/2026, 12:52)

El video `Videocaptura de pantalla_20261202_125149.webm` dura 22,583 s
y muestra la adquisición y el resultado final de una segunda maniobra.
La nueva base cerrada (SHA-256
`926092abbb5c98338f053dc6c7410cb1c118a8bfd4a869e45665df50da3387aa`)
contiene Trial 2867. Sus valores FVC 3,95 L, FEV1 3,15 L, PEF 6,60 L/s,
FET 3,98 s y EVol 100 mL coinciden con la tabla visible al terminar.
FIVC es 3,97 L. Esta maniobra no tiene captura USB; no se sintetizan
A2/A3 ni se afirma haber reproducido su transporte.

CurvePoints contiene 201 valores: 79 EXP + 81 INSP + 41 VT, con
INSPStart=79, VTStart=160, paso 0,05 L y amplitud 0,0627 L/s por unidad.
Se alimentó el modelo de presentación con esos valores y con FVC/FET/EVol
de la base. La comparación usa el frame a 18 s, donde el bucle final
verde está estable y también se muestra la maniobra anterior en violeta.
El video muestra además que la adquisición en vivo parte de otro origen
y Winspiro desplaza el bucle al presentar el resultado final.

Los ejes del frame son x=47 px para 0 L y x=334 px para 8 L;
y=379 px para 0 L/s y y=150 px para 14 L/s. Se seleccionaron únicamente
píxeles verdes dentro de la gráfica, por umbral RGB registrado en el fixture.
Los 77 puntos inspiratorios visibles de la proyección se encuentran a
≤0,619 px del píxel verde más próximo; la mediana es 0,357 px. Los 77
puntos espiratorios con flujo positivo evaluables tienen distancia máxima
0,697 px. El grosor y rasterizado de la línea limitan esta comparación:
no demuestra identidad de llamadas TeeChart ni precisión subpíxel.
Cuatro puntos inspiratorios finales quedan junto al borde izquierdo o fuera
de él y no se consideran verificados por el video.

La proyección inspiratoria termina en −0,10 L porque conserva los 81 pasos
originales: 3,95 − 81 × 0,05. No se fuerza a cero. Esa coordenada muestreada
no sustituye FIVC ni equivale a afirmar un exceso inspirado de 0,10 L:
la diferencia entre las métricas medidas FIVC y FVC es 0,02 L. La misma
distinción se aplica al extremo −0,28 L de la maniobra anterior.

`tests/fixtures/mir_winspiro_video_20261202.json` conserva hashes del video,
frame y base, parámetros y curva seleccionados, calibración de ejes y
carreras de píxeles verdes de la gráfica. Excluye nombres e identificadores
de paciente y el resto de la interfaz. `test_mir_winspiro_video.py` contrasta
los dos tramos visibles con tolerancia de 1,5 px y conserva el extremo
sin normalizar. La fórmula existente pasa el contraste sin cambios.
Esta evidencia cierra el cotejo de la **forma visible final** para esta
maniobra; las coordenadas nativas exactas, puntos recortados y el caso
USB A3=385 siguen siendo cuestiones diferentes.

### Inspiración final exagerada: USB, base y video (02/12/2026, 12:57)

`captura_fvc_2.pcapng` (SHA-256
`62541c02cca41de7ba810cb3e59169757c0b446ab51357929b33d5ea3b26d249`)
se asocia únicamente con Trial 2869 de la base cerrada suministrada,
SHA-256 `96308cb1841ae6a1d62d9b12ced6b75ac692df2fb12de01c88159c732e1bba79`.
El operador indicó que la primera inspiración fue deliberadamente menor
que la segunda. El video `Videocaptura de pantalla_20261202_125735.webm`
muestra esa adquisición y el resultado final.

El replay estricto consume las 956 operaciones USB seleccionadas. Los doce
parámetros y los 171 valores CurvePoints coinciden con Winspiro. A3 anuncia
y entrega 342 bytes (256 + 86), correspondientes a 58 EXP + 76 INSP + 37 VT.
FVC es 2,90 L, FEV1 2,25 L, PEF 5,40 L/s, FET 3,59 s y EVol 70 mL.
La base informa además FIVC=3,74 L; esa métrica se usa como evidencia
independiente de esta comparación y no se incorpora como nuevo resultado A2
sin haber establecido su mapeo USB.

La proyección conserva el extremo inspiratorio −0,90 L:
2,90 − 76 × 0,05. En el frame final a 20 s Winspiro muestra el eje de
volumen desde 0 hasta 4 L, con x=47..334 px, y el eje de flujo desde 0
hasta +7 L/s entre y=379..150 px. La rama llega al borde izquierdo con
flujo negativo; sus puntos de volumen negativo quedan recortados en ese
visor. NeumoFlow conserva y muestra esos puntos mediante sus ejes con signo.
La diferencia de métricas FIVC−FVC=0,84 L y la coordenada muestreada −0,90 L
son magnitudes diferentes; no se sustituye una por la otra.

Los 57 puntos inspiratorios visibles de NeumoFlow quedan a ≤0,549 px del
trazo verde del video; los 57 puntos espiratorios positivos evaluables,
a ≤0,624 px. Se usa el mismo umbral RGB que en el video anterior, con
calibración de ejes independiente para esta escala. Los 19 puntos finales
inspiratorios junto al borde izquierdo o fuera de él no se consideran
verificados por sus píxeles. El extremo negativo está respaldado por el
segmento guardado y la fórmula; no por una coordenada visible del video.

Fixtures: `mir_winspiro_exaggerated_20261202.json` y
`mir_winspiro_exaggerated_video_20261202.json`. Las regresiones de replay y
raster se incorporan a `test_mir_winspiro_20261202.py` y
`test_mir_winspiro_video.py`; las 103 pruebas MIR pasan. La fórmula de
presentación no necesitó cambios. Evidencia local y gráfica con el tramo
negativo completo: `tmp/mir-exagerada-20261202/`, especialmente
`comparacion-neumoflow.json`, `base/comparacion.json` y `bucle-neumoflow.png`.
No se reproduce la longitud impar A3=385 ni se amplía la liberación clínica.

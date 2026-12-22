# Importar y exportar estudios

En **Configuración → Importar / exportar** hay dos acciones:

- **Importar estudios desde una carpeta:** lee `.cow`, `.espiro`, `.wdb` y `.wsp`, sin recorrer subcarpetas. **Elegir base Winspiro…** permite seleccionar directamente una base. Muestra paciente, DNI/ID, fecha, cantidad de maniobras, origen, archivo y duplicados. Permite elegir filas. Los errores de archivos o sesiones aparecen en los detalles sin impedir revisar los demás.
- **Exportar estudios (.espiro):** permite seleccionar estudios de la base y guardarlos juntos. Para trasladarlos, llevar el archivo a otra instalación y elegir su carpeta desde Importar.

Los duplicados existentes se muestran desmarcados. Sin activar **Reemplazar los estudios duplicados seleccionados**, se omiten aunque se marque su fila. Activar la opción no selecciona filas automáticamente. La coincidencia se vuelve a comprobar al guardar, dentro de una transacción. Se compara el identificador estable del estudio y, como alternativa, paciente más fecha/hora exacta.

Reemplazar sustituye las maniobras y el informe del estudio duplicado. No sobreescribe la ficha personal de un paciente existente. Antes del primer reemplazo se crea una copia SQLite completa en `backups/antes-importar-<fecha>.sqlite3`, junto a la base de datos. Los archivos de origen permanecen intactos. Si falla una escritura, la transacción completa se revierte.

## Lotes grandes y avance

La lectura muestra una barra, el número de archivos procesados y el archivo
actual. La preparación de la tabla y la importación tienen sus propios
contadores. La tabla se completa en tandas para mantener la interfaz disponible.
Las actualizaciones del trabajador se limitan a unas diez por segundo.

La vista previa guarda las curvas y el COW original en un directorio temporal
privado; conserva en memoria los datos de las filas, sin acumular todas las
curvas. Necesita espacio libre en el disco temporal. La lectura usa una sola
conexión a SQLite y las búsquedas por paciente/fecha tienen un índice. No hay un
límite de 10.000 archivos por carpeta: ese límite corresponde a cada paquete
`.espiro`, no a un lote de archivos COW.

**Cancelar operación** interrumpe la lectura entre archivos o estudios. Durante
la importación revierte la transacción completa; no deja un lote parcialmente
guardado. El archivo o estudio que se está procesando debe terminar antes de
atender la cancelación. Los errores individuales siguen apareciendo en los
detalles; se muestran hasta 200 observaciones para mantener la vista ágil.

Las pruebas incluyen una carpeta de 14.000 archivos con lector sintético, una
tabla de 14.000 estudios y la reversión de escrituras al cancelar. Esto verifica
el manejo de lotes; el tiempo real depende del tamaño de los COW, el disco y el
equipo.

## Breeze

Se admiten los perfiles comprobados de COW 510: exportación en formato 6.2 y exportación cifrada 6.4.1. El productor puede indicar 6.4.1 en ambos casos. El descifrador de interoperabilidad está incluido en Python y no requiere OpenSSL, instalaciones ni configuración adicional en Windows. Se validó con vectores de RFC 2268, un COW sintético cifrado independientemente con OpenSSL y los 21 estudios proporcionados (19 pares de formato y dos visitas de jeringa).

Se importan las maniobras FVC reales (EffortTypeID=0) de etapas 1/PRE y 3/POST. Las etapas que no correspondan a PRE/POST generan un error explícito para esa visita; no se convierten silenciosamente. Los registros predichos/compuestos no se convierten en maniobras adicionales. Una visita sin maniobras FVC reales se muestra como no importable. Otras modalidades no se incorporan como estudios de nuestra app.

Se preservan las fechas, informes, condiciones ambientales, referencia histórica de calibración, indicador de jeringa, valores originales, códigos ATS y las ramas inspiratoria/espiratoria. FEV1/FVC se convierte de porcentaje a razón y el pico se toma de FEFMax en L/s, no del PEF de Breeze en L/min. No se recalculan mediciones ni se vuelve a aplicar BTPS. Las curvas originales y el COW completo quedan conservados en la procedencia del estudio, además de la curva preparada para visualizar.

Las casillas de inclusión reflejan EffortSelected. Todas las maniobras reales se guardan, aunque Breeze no las haya seleccionado: en ese caso aparecen inicialmente sin incluir en el sumario y se pueden seleccionar desde la pantalla de medición. Se informa esto en la vista previa. El sumario de la aplicación se arma con las maniobras incluidas, no se copia como una segunda maniobra el compuesto de Breeze.

Los predichos recuperados se usan como **Breeze original**, sin reemplazarlos por GLI. Los z-scores se calculan como **(medido − predicho) / desviación estándar**, usando los registros originales Predicted (tipo 1) y StandardDeviation (tipo 5). El cociente FEV1/FVC y su desviación se convierten juntos de porcentaje a razón. Se muestran en medición, sumario e informe, indicando su procedencia. Si falta una desviación positiva válida, hay registros de referencia ambiguos o es un estudio de jeringa, se muestra «–». Los estudios ya importados recuperan la desviación del COW conservado, comprobando su hash y correspondencia, sin reimportar ni modificar mediciones. El formato `.espiro` conserva estas referencias. No se infieren límites normales históricos ni calidad ATS/ERS moderna. En fichas nuevas de Breeze 6.4.1 se leen SexListID (1 masculino, 2 femenino) y RaceListID (1 caucásico, 2 Black, 3 hispano). Se contrastaron los códigos con las columnas del catálogo y las referencias exportadas. La importación utiliza los códigos originales y conserva los predichos. Black e hispano se conservan como categorías de Breeze sin asignarles ecuaciones étnicas de otro catálogo. Los códigos desconocidos, incluido el 5, quedan pendientes de revisión. Se omiten las jeringas para esta asignación. La etnia predeterminada del alta manual no se aplica.

Desde la versión 1.0.22 el inicio normal omite la revisión de fichas de Breeze, incluso si quedó pendiente. Solo al ejecutar NeumoFlow con la opción manual `--reparar-breeze` se completan una sola vez los campos vacíos de fichas creadas desde Breeze si coinciden el identificador, el documento, la visita y el hash del archivo conservado. Se omiten fuentes dañadas y datos contradictorios. Antes de modificar fichas se crea una copia en `backups/antes-datos-breeze-*.sqlite3`. Los datos ya cargados se conservan. La configuración y la calibración activa del equipo no se modifican al importar.

## Winspiro

1. Cerrá Winspiro y copiá `WinSpiroPRO.wdb`, o exportá una base de pacientes
   desde Winspiro. Se admiten `.wdb`/`.wsp` de formato Jet con las tablas
   verificadas; la extensión por sí sola no garantiza compatibilidad.
2. En Importar pulsá **Elegir base Winspiro…**, o elegí la carpeta que la contiene.
3. Revisá pacientes, fechas, duplicados y observaciones; importá las filas deseadas.
4. Abrí cada estudio y revisá las curvas. Las maniobras marcadas **Aceptable o Mejor**
   en Winspiro ya tendrán **Incluir** activado; podés modificar esa selección.

Se recuperan FVC, VC lenta (SVC) y MVV de fases PRE/POST, sus fechas y horas,
antropometría de la visita, informes y notas, resultados, calidad y equipo de
origen, predichos y LIN guardados. No se recalculan resultados, BTPS ni referencias.
Las fórmulas de z-score se conservan como texto: no se ejecutan ni se sustituyen
por GLI. Las etapas de provocación y otras modalidades se señalan como omitidas.

`SubjectCode` se copia a DNI/ID; hay que comprobar que sea el documento. Si ese
código coincide con una ficha de distinto nombre o nacimiento se rechaza la
unión. La ficha existente no se sobrescribe. **Aceptable o Mejor** activa el tilde
Incluir en FVC, SVC y MVV: `Acceptable=1`, `BestChoosen=1` o el identificador de
mejor maniobra de la sesión (`BestTrialID`, `VCBestTrialID`, `MVVBestTrialID`)
para el tipo correspondiente. Sin ninguna de esas marcas queda sin incluir
(FVC pendiente). El orden y los códigos de calidad se conservan como
procedencia; no se usan como sustitutos de las marcas explícitas.

Las curvas FVC BYTE usan el modelo de dibujo Winspiro ya comprobado para MIR.
SVC/MVV reconocidas conservan volumen e intervalo originales y se muestran
con inspiración hacia abajo. La duración de la curva MVV no se toma como
ventana de cálculo. Si una codificación no es compatible, se conservan sus
bytes y resultados con un aviso, sin inventar una curva.

El lector Python `access-parser` se incluye en Linux/Windows; el operador no
necesita Access, ODBC ni MDB Tools. Sólo se lee una copia temporal y se rechazan
bases con bloqueo o que cambien durante la copia/lectura. Límite: 512 MiB.
Cancelar se atiende entre tablas/sesiones; la importación usa la transacción y
el control de duplicados existentes. Exportar como `.espiro` conserva estos datos.

En la base proporcionada se recuperaron 975 estudios, 2.651 FVC y diez SVC/MVV
de 708 pacientes. Se informaron 27 sesiones sin pruebas compatibles y dos curvas
antiguas SVC/MVV sin dibujo. Se comprobó la importación en SQLite temporal,
975 duplicados al repetirla y el hash original sin cambios. Una lectura
independiente con MDB Tools contrastó tablas y blobs. El adaptador respeta la
longitud declarada de campos largos Jet: el lector 0.0.6 devuelve bytes extra
en ciertos desbordamientos. No se incluyen bases reales en las pruebas.

## Formato propio, versión 3 (lectura compatible con versiones 1 y 2)

`.espiro` es un ZIP comprimido que contiene:

- `manifest.json`: identificador `espirometro.studies`, versión entera 3, fecha de exportación y lista de archivos con SHA-256.
- `studies/000001.json`, etc.: objetos UTF-8 con `patient`, `session` y `maneuvers`.

La versión 2 incorporó la selección de ecuaciones por parámetro. La versión 3 añade la lista `respiratory` con las mediciones SVC/MVV, sus curvas, muestras y estados de inclusión. Se siguen leyendo paquetes de versiones 1 y 2. Las instalaciones antiguas rechazan la nueva versión para evitar pérdida silenciosa de mediciones.

Incluye los datos del paciente, identificadores estables, antropometría de cada visita, informe, estados de inclusión/impresión, fases, resultados exactos, muestras, parámetros de procesamiento y curvas. Si el origen era Breeze, también conserva su procedencia y archivo original. No usa pickle, ejecutables ni rutas de extracción. Los paquetes contienen datos personales y **no están cifrados**.

La lectura comprueba versión, campos, hashes, fechas, estados, números finitos y curvas; rechaza nombres repetidos, estudios repetidos, archivos no declarados y versiones desconocidas. Límites: hasta 10.000 estudios, 128 MiB por entrada y 512 MiB descomprimidos en total. La exportación se escribe en un archivo temporal, se verifica y se publica mediante reemplazo atómico. No exporta configuración local, logos del informe ni la calibración activa del equipo; para eso se necesita un respaldo completo de la instalación.

## Validación

Las pruebas sintéticas cubren intercambio entre dos bases temporales, precisión de valores y curvas, omisión/reemplazo con copia de seguridad, conflictos de identidad, reversión ante error, archivos dañados y estados de la vista previa. No requieren equipo USB ni incluyen datos personales reales.

```
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -q
```

La distribución Windows incorpora estos módulos automáticamente con el empaquetado existente; hay que reconstruir el ejecutable/instalador para llevar este cambio a otra computadora.

Referencia del decodificador legado: [RFC 2268, RC2](https://www.rfc-editor.org/rfc/rfc2268). El formato propio no usa RC2.

## Presentación volumen-tiempo FVC

Los puntos exportados por Breeze pueden conservar un reloj de adquisición con
inicio distinto de cero, y el registro combinado puede contener inspiración
antes o después de la espiración. Por eso no se usa directamente `acq_curve`
como superposición final de volumen-tiempo.

`app/fvc_display.py` prepara una vista de la rama original
`FVLExpiratorySourceData`, tanto para los estudios ya importados como para los
nuevos. Se conserva la rama completa para flujo-volumen y no se escribe la
transformación en la base de datos ni en los COW originales.

Cuando están presentes y son consistentes, se recupera el origen de tiempo
exportado mediante dos expresiones independientes:

- `último tiempo espiratorio − ExpTime`;
- `tiempo del punto de flujo máximo − ToFEFMax`.

Sólo se usa ese origen si ambos coinciden dentro de 0,005 s (resolución del
canal temporal comprobado, escala 200) y queda dentro de la rama. Se traslada
el tiempo a ese origen y el volumen a la base del tramo espiratorio. Si el
origen cae entre dos puntos, se interpola únicamente ese segmento de dibujo
para iniciar la vista en t=0, manteniendo los puntos posteriores originales.
El volumen en t=0 puede ser positivo: no se fuerza a cero ni se redefine BEV.
No se integra el flujo, no se recalcula un tiempo cero ATS, ni se modifican
FVC, FEV1, cocientes, duración, predichos o BTPS.

Si faltan esos tiempos o no son consistentes, sólo se traslada el primer punto
espiratorio a t=0 y volumen=0; no se supone un origen clínico más preciso. Si
falta la rama espiratoria original o es ilegible, no se sustituye por el ciclo
inspiratorio completo como si fuera una espiración comparable.

La misma vista se usa al revisar FVC, en el Sumario y en sus gráficos del PDF.
Las nuevas capturas nativas usan su `vol_curve` espiratoria ya calculada; los
registros nativos antiguos que sólo conservan `acq_curve` tienen una traslación
simple de origen. La captura en vivo conserva la señal completa y muestra la
preparación o el flujo cero desde el comienzo. SVC, MVV y calibración conservan
sus curvas completas y su escala temporal propia.

Las pruebas cubren desfases temporales, rama espiratoria independiente,
recuperación consistente del origen, metadatos incompletos, conservación de
los blobs y resultados guardados, colores y selección, Sumario y captura en vivo.

## Revisión de pacientes antes de importar

La vista previa identifica posibles coincidencias con fichas existentes mediante
DNI/ID, nombre y fecha de nacimiento, tolerando acentos, mayúsculas y espacios.
También señala documentos con distinta puntuación. Una coincidencia dudosa se
marca **Revisar paciente** y conserva el estudio en la lista, incluso si el
DNI de Winspiro coincide con una persona de nombre diferente.

**Revisar pacientes…** permite resolver los pacientes de los estudios marcados.
Al pulsar **Importar seleccionados**, la revisión se abre automáticamente para
las identidades que todavía lo requieren. Por cada paciente se puede:

- Elegir una ficha existente, con búsqueda por nombre o DNI.
- Crear una ficha nueva. Si el DNI/ID ya existe, se pide el DNI correcto o se
  permite dejarlo vacío; el identificador de origen queda conservado.
- Omitir sus estudios, o cancelar la revisión sin iniciar la importación.

La decisión se aplica a todas las visitas seleccionadas de esa identidad. No
se sobrescriben los datos personales de la ficha de destino. Se conservan la
identidad de origen en la procedencia del estudio y una vinculación local para
futuras importaciones. Las vinculaciones y estudios se guardan en la misma
transacción; si cambia la ficha elegida durante la revisión, se exige revisarla
de nuevo. La vinculación no permite trasladar un estudio ya asignado a otra
persona ni reemplazarlo por uno de un paciente diferente. Los duplicados de
estudios siguen requiriendo la opción explícita de reemplazo, con copia previa.

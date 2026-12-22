# Controladores de espirómetros

La sesión de estudio usa `SpirometerDriver`, definido en
`app/devices/base.py`. El controlador CPFS/D adapta el transporte y el
procesamiento existentes; sus algoritmos, filtros, calibración y métricas
permanecen en los módulos actuales. `StudySessionWorker` ya no interpreta
paquetes USB, canales ADC ni una frecuencia fija de 100 Hz.

El equipo se selecciona en **Configuración → Espirómetro**. La selección se
guarda como `spirometer_driver`. Cambiarla requiere terminar la conexión
activa. Si falta un controlador guardado, la aplicación lo muestra como no
disponible y no conecta silenciosamente otro equipo.

## Responsabilidades

| Controlador | Sesión e interfaz de NeumoFlow |
|---|---|
| USB/serie, puertos, comandos, encuadre y errores | Hilo de adquisición, inicio, parada y navegación |
| Ceros, filtros, calibración y conversión a unidades físicas | Marcado del esfuerzo SVC/MVV usando el reloj entregado |
| Reloj del instrumento e integridad de sus muestras | Gráficos con puntos `(segundos, litros, L/s)` |
| Corrección ambiental y procedencia de los resultados | Persistencia, PRE/POST, referencias e informes |
| Adaptación al motor de análisis o resultados calculados por el equipo | Presentación del resultado normalizado y de su calidad declarada |

Los límites de captura siguen siendo 30 s para FVC y 60 s para SVC/MVV;
MVV usa el intervalo marcado de 12/15 s. Se aplican al tiempo del
controlador, no a `cantidad_de_muestras/100`.

## Contrato

El constructor no abre hardware. `open`, `prepare`, `read_samples`,
`start_capture`, `finish_capture` y `close` se ejecutan en el hilo del
worker. `close` debe ser idempotente y liberar una apertura parcial.
`read_samples(timeout_ms=100)` debe retornar en tiempo acotado: una lista
vacía es reposo/timeout normal; las desconexiones o pérdida de integridad
deben producir un error claro desde el controlador.

`DeviceSample` define:

- `t_s`: tiempo de la muestra en segundos, creciente según un reloj conocido.
- `flow_lps`: L/s, positivo para espiración, negativo para inspiración.
- `interval_s`: duración real del intervalo medido, o `None` para un punto.
  El worker no inventa 10 ms cuando el equipo no los proporciona.
- `volume_l`: volumen opcional proporcionado/reconstruido por el equipo.
- `raw` y `metadata`: datos y procedencia específicos del instrumento.
- `native`: contexto interno opcional del adaptador, nunca interpretado por
  el worker. CPFS lo usa para conservar sus muestras y algoritmos históricos.

`capture_sample` rebasa el reloj al primer punto de la maniobra. Se puede
sobrescribir para usar un contador validado y aplicar una sola vez las
correcciones ambientales propias del equipo. El controlador debe conservar
los mismos filtros y estado de encuadre mientras descarta datos en reposo.
`start_capture` no implica una nueva puesta a cero.

`preview` produce la adquisición completa, con flujo y volumen con signo.
`finish_capture` devuelve `CaptureResult(samples, params)`. Puede finalizar
la adquisición y descargar los resultados del instrumento si el protocolo
lo requiere. En CPFS el stream permanece abierto entre esfuerzos.
El worker llama al envoltorio común `finalize_capture`, que agrega identidad,
reloj, perfil de calidad y ambiente, rechaza procedencias incompatibles y
comprueba curvas/JSON finitos antes de entregar el resultado a la interfaz.

Para instrumentos que descargan proyecciones distintas, el método opcional
`render_saved_curves(params)` devuelve `DisplayCurves`: coordenadas FV
`(litros, L/s)` y VT `(segundos, litros)`, más el identificador del modelo.
Debe ser puro: no abre hardware ni altera resultados o registros guardados.
La interfaz lo usa al finalizar y al reabrir, también en sumario e informe.
No se inventan tiempos para puntos FV ni flujos para endpoints VT. Si el
controlador no implementa la proyección o falla, se usan las curvas guardadas.

## Resultados y procedencia

Se conserva el formato que consumen los estudios y los informes:

```python
CaptureResult(
    samples=[...],  # registros JSON; CPFS conserva sus tuplas crudas anteriores
    params={
        "fvc": 3.0,       # litros
        "fev1": 2.4,      # litros
        "pef": 6.0,       # L/s
        "fev1_fvc": .8,   # fracción, no porcentaje
        "fef2575": 2.5,   # L/s, o None si no está disponible
        "duracion": 5.0,  # segundos
        "vol_curve": [(0., 0., 0.), ...],
        "acq_curve": [(0., 0., 0.), ...],
        "device": {
            "driver_id": "fabricante-modelo",
            "results_source": "device",  # o nombre/version del motor usado
            "serial": "...",
        },
        "environment": {...},
    },
)
```

Una curva comprimida del instrumento y las métricas finales del equipo son
fuentes distintas. El controlador debe declararlas y no sustituir FEV1/FET
por cálculos derivados de la curva. Tampoco debe aplicar BTPS o factores diarios
del CPFS a una señal MIR ya corregida. Los campos de metadatos deben
identificar las correcciones, el modelo y el reloj utilizados.

El perfil de calidad `neumoflow-fvc-100hz-v1` está habilitado para el CPFS
actual. Un controlador nuevo tiene `quality_profile=None` por defecto:
no se reanaliza su curva con el detector existente y la interfaz informa
que no tiene evaluación automática de NeumoFlow. La calidad original del
equipo se conserva en un campo propio, por ejemplo `device_quality`.
El campo `quality_version` pertenece al esquema de evaluación existente;
no es una versión genérica del protocolo del fabricante.

## Agregar un controlador

Crear una subclase de `SpirometerDriver` que implemente sus métodos
abstractos. Declarar `DriverDescriptor` con ID estable, nombre, modos
admitidos y capacidades reales. Para funciones aún no implementadas, no
declarar la capacidad. Los métodos ambientales son del controlador:
`environment_for_patient`, `describe_environment` y `calibration_date`.

La pantalla con jeringa comparte tabla, gráfica y ciclo de conexión; el perfil
`cpfs` conserva su cálculo y guardado de factores. El perfil `mir-verification`
usa `begin_calibration`, `capture_calibration_stroke` y `end_calibration`
propios, devuelve información con `calibration_info` y registra los volúmenes
del dispositivo sin aplicar ganancias CPFS. Ofrece verificación sin escrituras o ajuste nativo
MIR mediante `apply_device_calibration`, ejecutado por la cola del worker.
`calibration_applied` informa sólo tras comprobar la lectura de coeficientes;
la cancelación del ajuste restaura el respaldo. El nombre de perfil
`mir-verification` identifica ambos modos para conservar el contrato existente.
`end_calibration` también se ejecuta al fallar o cancelar la sesión; `close`
debe seguir siendo idempotente. Otros instrumentos pueden mantener su calibración en el equipo
o en su software original; `calibration_profile=None` impide enviarles
el procedimiento CPFS. Un procedimiento nuevo requiere su propio perfil
de calibración, separado de la sesión y de las métricas del estudio.

Para un módulo incorporado al proyecto, registrarlo en el catálogo de
controladores mediante una fábrica:

```python
register_driver(MiControlador.descriptor, MiControlador)
```

También se admiten paquetes Python instalados con un entry point:

```toml
[project.entry-points."neumoflow.spirometers"]
mi_equipo = "mi_paquete.controlador:MiControlador"
```

No se descarga código ni se explora hardware al enumerar controladores.
Los fallos al cargar un paquete quedan en `app.devices.plugin_errors`.
No registrar dos implementaciones con el mismo ID. Los paquetes deben
ser de confianza, porque se ejecutan como código Python de la aplicación.

En los instaladores congelados, los nuevos módulos, entry points y sus
dependencias deben incluirse al compilar una nueva distribución. No se
promete instalación de paquetes Python dentro del ejecutable ya publicado.
Este paso afecta al empaquetado, no al worker ni al funcionamiento del estudio.

## Validación y estado MIR

`tests/test_device_drivers.py` usa un instrumento simulado con intervalos
irregulares y sin ADC CPFS. Comprueba adquisición, marcado temporal,
persistencia, selección, capacidades, procedencia y liberación ante fallos.
Las pruebas CPFS anteriores comprueban continuidad entre capturas, ceros,
datos crudos y corrección ambiental conservados.

El lector offline MIR está en el repositorio vecino:
`espirometro/MIR/protocolo/leer_minispir.py`. Abre PCAP/PCAPNG o JSONL y
genera HTML/SVG, CSV y JSON. Conserva los resultados A2 del equipo y distingue
la FV base de la VT reconstruida.

NeumoFlow también incluye `mir-minispir-ii`, un controlador USB FVC/SVC/MVV en
validación, tanto para banco como en modo paciente sin liberación clínica.
Ver [prueba MIR](mir-minispir.md) y [SVC MIR](mir-svc.md). Está restringido al
perfil de identificación MiniSpir II 1.9 observado. Las métricas provienen
del equipo. FVC conserva tiempos de entrega USB y proyecciones preliminares;
SVC espiratoria/inspiratoria usa volúmenes `20` y el intervalo del registro `40`.
No se aplican filtros ni algoritmos CPFS. [MVV MIR](mir-mvv.md) usa inicio `04`,
volúmenes cada 20 ms, fin automático `04 00 00` y MVV de A2[54]/10.
La curva de 500 volúmenes dura 10 s; no se atribuye esa duración a la ventana
de cálculo del resultado nativo. La interrupción manual guarda curva sin MVV.

## MIR Spirobank II New

### Bluetooth en Windows

Emparejá MIR DEVICE en Windows. En Más opciones de Bluetooth → Puertos COM
identificá el COM saliente de MIR DEVICE (servicio de puerto serie SPP).
En NeumoFlow elegí Configuración → MIR Spirobank II New → Bluetooth y elegí
ese COM. Usá Actualizar puertos si emparejaste después de abrir la pantalla.
NeumoFlow guarda el número y el identificador del puerto. Si cambia el
emparejamiento, volvé a elegirlo. No se sondean otros puertos.

FVC, SVC, MVV y verificación de 3 L usan el mismo protocolo de adquisición
que en Linux. El ajuste requiere USB. La implementación para Windows se
probó con puertos simulados y capturas de Linux. Falta verificar el enlace
con hardware en Windows.

### Bluetooth en Linux

En Configuración elegí MIR Spirobank II New y Bluetooth. Debe haber un único
MIR DEVICE emparejado en BlueZ. NeumoFlow abre el canal serie al preparar
el estudio o la verificación. USB sigue siendo la opción inicial y la única
para ajustar coeficientes. No hay cambio automático a USB durante el uso de Bluetooth.

Para verificar, conectá la jeringa de 3 L y seleccioná Calibración → Iniciar
verificación MIR. Empezá al aparecer «Captura continua activa». Con la unidad
probada, 15 s sin movimiento al inicio cerraron la captura. En ese caso
volvé a iniciarla. El 20/12/2026 se probaron por Bluetooth el inicio 86/08,
seis marcadores A3/A1 y la parada 1C. Las duraciones son aproximaciones
del reloj anfitrión. La prueba de banco no certifica calibración clínica.

Las pruebas de banco por RFCOMM con jeringa y firmware 3.2 abarcan FVC,
SVC espiratoria y MVV. Se reciben registros de tres bytes sin sondeo.
A2 devuelve un paquete con longitud BE24 total y suma BE16 de cabecera
y contenido. Tras los 146 bytes de resultados viene la curva FVC.
Una MVV sin valor nativo conserva la curva como incompleta.
En la interfaz se comprobó la recepción por Bluetooth de FVC con y sin
inspiración final, EVC, IVC y MVV. Falta validación clínica.

#### Ajuste Bluetooth en simulación

La prueba `tests/test_mir_bluetooth_adjustment.py` reproduce en memoria los
12 recorridos de la captura USB de WinspiroPRO. La trama USB 6877 contiene
`00a400a4`. La rutina que construye siete bytes en WinspiroPRO 7.4.1
(0x24fd50c a 0x24fd55a) sugiere un formato serie distinto. El simulador
usa esa hipótesis y respuestas fragmentadas. No hay evidencia física de
escritura, confirmación ni restauración por Bluetooth. El transporte RFCOMM
real carece de escritura y rechaza el comando de ajuste.

Si se corta el enlace tras poner los valores a cero, el respaldo en el
registro no restaura por sí mismo la unidad. La prueba simula la vuelta
del enlace dentro de la misma sesión y comprueba la serie antes de restaurar.
No cubre reiniciar NeumoFlow ni reconectar automáticamente el hardware.
Para habilitar escrituras falta contrastar el intercambio con una captura
serie del fabricante y validar la recuperación en un banco de pruebas.

#### Identificación independiente

Con el equipo emparejado, encendido y sin USB, consultá la dirección de
MIR DEVICE con `bluetoothctl devices`. Desde la raíz de NeumoFlow ejecutá
`python -m app.devices.mir_bluetooth DIRECCION` usando esa dirección.
Se usa el canal RFCOMM 1 observado por SDP. Si cambia, indicá el canal
anunciado por Serial Port con `--channel`.

En la prueba del 20/12/2026, la consulta inmediata no respondió. Con
una pausa de 1,25 s tras conectar y el byte FF de inicio de WinspiroPRO,
los 32 bytes coincidieron con la identificación USB de la misma unidad.
La herramienta valida el perfil 3.2 y cierra el enlace.

### Conexión USB

WinspiroPRO identifica la unidad probada como «Spirobank II New». El descriptor
USB muestra «spirobank II». Se conserva el ID original para los estudios guardados.

El perfil `mir-spirobank-ii` incorpora FVC para USB 152b:0001,
identificación interna 0D, firmware 3.2 y variante C5. Comparte el inicio 08,
registros de flujo 10, parada 1B y consultas A2/A3 con MiniSpir. El dispositivo
puede emitir 04 automáticamente durante FVC. Tres capturas físicas del
19/12/2026 se conservan en `tests/fixtures/mir_spirobank_ii_32.json`. A2
tiene 146 bytes, con cantidades de FV espiratoria y VT en palabras 71 y 69
(índice desde cero). La palabra 72 contiene el número de puntos inspiratorios finales (73 en la
tercera prueba). La rama inspiratoria se proyecta con la escala compartida
observada. Se verificó la lectura del ajuste nativo (81) y del factor 87.

En una cuarta FVC con parada manual y sin inspiración final, los 12 parámetros
decodificados coincidieron con TrialsParameters de WinspiroPRO tras convertir
unidades. Los 77 puntos FV espiratorios y 44 VT de A3 coinciden con los
121 bytes de TrialsCurves, con inicio de inspiración e inicio VT en 77.
La prueba usa `tests/fixtures/mir_spirobank_winspiro_fvc_32.json` y omite
los sondeos de espera. El cotejo de datos almacenados no valida la proyección
gráfica VT, la calidad clínica ni la rama inspiratoria de otras maniobras.

En la segunda FVC cotejada con Winspiro, A3 llegó en dos bloques de 256 y
142 bytes. Los 199 valores coinciden con TrialsCurves (76 espiratorios,
82 inspiratorios y 41 VT). A2 coincide con 20 parámetros de TrialsParameters.
Para el perfil 3.2 con inspiración y FIVC positiva se leen FIVC, FIV1,
FIV1/FIVC y PIF en las palabras 23–26, FIF25, FIF50, FIF75 y R50 en 45–48.
Las relaciones se guardan como fracciones. La FIVC de 4,07 L procede de A2.
El recorrido gráfico de 82 pasos de 0,05 L no mide la FIVC. El video muestra
los mejores valores de la sesión, por lo que el cotejo individual usa la base.
Prueba en `tests/fixtures/mir_spirobank_winspiro_inspiration_32.json`.

SVC usa un intervalo de 108 ms, registros 20 de volumen, aviso 01
de perfil listo y final automático 04. Dos capturas EVC con perfil respiratorio
confirmaron A2 de 146 bytes, EVC/IVC/VC en palabras 54/55/57, IC en 56,
ERV en 59 y los parámetros siguientes en 60–66. La palabra 58 corresponde
a IRV (parámetro 81 de Winspiro, en centilitros en A2). Una tercera EVC
con perfil y parada manual 1B confirmó 12 mediciones frente a WinspiroPRO.
IVC figura como cero en la base y se conserva como ausente en NeumoFlow.
Los 597 bytes de TrialsCurves coinciden con la cabecera y 198 muestras
de volumen USB. La prueba usa `tests/fixtures/mir_spirobank_winspiro_svc_32.json`.
En una IVC independiente, el controlador detectó la dirección desde A2
(EVC ausente, IVC y VC de 4,01 L). Los 12 valores medidos y los 618 bytes
de TrialsCurves (cabecera y 205 muestras cada 108 ms) coincidieron con
WinspiroPRO. La prueba de parada manual usa
`tests/fixtures/mir_spirobank_winspiro_ivc_32.json`.

MVV usa inicio 04, volúmenes 20 cada 20 ms y final nativo 04.
La primera captura dio A2 de 146 bytes, palabra 67=971 (97,1 L/min
según la escala MIR observada). La curva contiene 264 volúmenes; la duración
de esta curva no se usa como ventana de cálculo del dispositivo. Una parada
manual conserva la curva sin MVV.

El 20/12/2026 WinspiroPRO mostró y guardó 86,4 L/min (parámetro 35),
igual que A2, palabra 67 = 864. Se registró el final automático 04 00 00
antes de descargar A2. Los 1314 bytes de TrialsCurves coinciden con la
cabecera y las 437 muestras USB de 20 ms. La curva abarca 8,74 s.
La prueba reproduce `tests/fixtures/mir_spirobank_winspiro_mvv_32.json`
y contrasta la curva del controlador con la lectura del importador.

En la verificación con jeringa de 3 L, los comandos 81/87 leen
coeficientes y factor, 86/08 inicia, A1/A3 informan el volumen completado
y 1C finaliza. En una captura se observaron cinco marcadores y final nativo
04 con un recorrido parcial, que se descarta. Se conserva el registro
`tests/fixtures/mir_spirobank_syringe_32.json`. El ajuste de 3 L se selecciona explícitamente.
La captura de WinspiroPRO del 19/12/2026 (firmware 3.2, turbina reutilizable)
reproduce 12 volúmenes y −1,64 % en ambos sentidos. La trama 6877 contiene
`00 a4 00 a4`. La prueba usa `tests/fixtures/mir_spirobank_adjust_32.json`.
Al invertir el sentido se confirma el recorrido anterior. Un fin automático
antes de aplicar restaura el respaldo. El 19/12/2026 se verificó con jeringa de 3 L el ajuste de NeumoFlow
(lectura USB `00 ba 00 8a`). Los nueve recorridos quedaron entre 2,94 y
3,08 L y cumplieron los criterios de verificación del programa. Tras apagar y encender
la unidad, se releyeron los mismos coeficientes por USB (espiración +1,86 %,
inspiración +1,38 %). La evaluación automática de calidad sigue pendiente.

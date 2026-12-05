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
por cálculos experimentales. Tampoco debe aplicar BTPS o factores diarios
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
genera HTML/SVG, CSV y JSON. Conserva los resultados A2 del equipo y rotula
como experimentales FV base y VT reconstruida.

NeumoFlow también incluye `mir-minispir-ii`, un controlador USB FVC/SVC/MVV en
validación, tanto para banco como en modo paciente sin liberación clínica.
Ver [prueba MIR](mir-minispir.md) y [SVC MIR](mir-svc.md). Está restringido al
perfil de identificación MiniSpir II 1.9 observado. Las métricas provienen
del equipo. FVC conserva tiempos de entrega USB y proyecciones experimentales;
SVC espiratoria/inspiratoria usa volúmenes `20` y el intervalo del registro `40`.
No se aplican filtros ni algoritmos CPFS. [MVV MIR](mir-mvv.md) usa inicio `04`,
volúmenes cada 20 ms, fin automático `04 00 00` y MVV de A2[54]/10.
La curva de 500 volúmenes dura 10 s; no se atribuye esa duración a la ventana
de cálculo del resultado nativo. La interrupción manual guarda curva sin MVV.

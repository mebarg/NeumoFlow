# MVV nativa del MIR MiniSpir II (02/12/2026)

MVV está disponible en el controlador `mir-minispir-ii`, como versión de
validación sin liberación clínica. Usa el resultado calculado por el equipo.
No aplica la integración de flujo ni el intervalo manual del CPFS/D.

## Uso

1. Seleccionar MIR MiniSpir II en Configuración → Espirómetro y abrir el estudio.
2. Abrir MVV, seleccionar PRE/POST y esperar que el equipo esté preparado.
3. Iniciar con el botón o Espacio y realizar respiraciones profundas y continuas
   con supervisión. El MiniSpir termina automáticamente; no hay botón para
   marcar el inicio del intervalo ni opción de 15 segundos en este equipo.
4. Con un resultado válido queda marcada Incluir por defecto; revisar curva y
   resultado y destildarla si corresponde. El aviso de validación
   se conserva en la tabla de maniobras y la exportación. El informe usa un pie con
   referencias, modelo del equipo y versión de NeumoFlow, sin el bloque técnico
   de validación.

Espacio durante la adquisición interrumpe la prueba. Se guarda la curva parcial,
sin descargar ni informar MVV. Una captura incompleta no puede incluirse.
La referencia de maniobra de MIR está en la
[guía rápida MiniSpir, página 4](https://spirometry.com/media/spirometry-wp-content/uploads/2020/04/Quickguide-MINISPIR-2.pdf#page=4).

## Protocolo contrastado

La evidencia es `captura_mvv.pcapng`, la base Winspiro `WinSpiroPRO.wdb`
(Trial 2880) y el video `Videocaptura de pantalla_20261202_225851.webm`.
El fixture `tests/fixtures/mir_mvv_20261202.json` conserva las operaciones USB,
curva, parámetros seleccionados, catálogo y hashes de captura/base, sin ficha
de paciente.

| Paso | Evidencia |
|---|---|
| Identificación | OUT `00`, bulk de identidad MiniSpirII1.9 |
| Inicio | IN `04` → `40 00 14`, intervalo nativo 20 ms |
| Muestreo | IN `01`: 500 registros `20`; volumen `(BE16 − 5000) / 100` L |
| Fin | IN `01` → `04 00 00`, espontáneo; no se envía OUT `1B` |
| Resultado | IN `A2`, longitud BE32 120, bulk de 120 bytes |
| MVV | Palabra BE16 de índice cero 54, divisor 10; flags A2[3] = 4 |

El valor es **100,8 L/min** (A2[54] = 1008), idéntico al parámetro 35 y al
resultado visible en Winspiro. No hay descarga A3. Los 1503 bytes de la curva
guardada coinciden exactamente con cabecera `40 00 14` + 500 registros `20`.
El catálogo identifica MVV en L/min; no se deducen VT ni frecuencia respiratoria.
La tabla MVV del MiniSpir oculta VT y FR, porque no hay resultados nativos
identificados para esas columnas. SVC conserva sus propios VT y FR.

El tiempo desde inicio USB hasta fin es aproximadamente 12,07 s. La primera
muestra llega unos 1,95 s después del inicio; la curva nativa contiene 500 ×
0,02 = **10 s**. No se estira a 12 s ni se toma ese tiempo de curva como ventana
de cálculo MVV. `interval_seconds` queda nulo; `curve_duration_s` conserva 10.
La pantalla distingue «Curva/intervalo (s)» y explica la duración en la celda.

Se conserva la curva completa, incluso por debajo de cero. El flujo derivado
de diferencias de volumen sirve únicamente para transportar muestras; la curva
volumen-tiempo y el resultado nativo no dependen de una integración de ese flujo.
En pantalla y en el informe se presenta con signo de volumen invertido respecto
al nativo: inspiración hacia abajo y espiración hacia arriba, como CPFS/D.
Los bytes originales, las muestras y `acq_curve` permanecen sin cambios.

## Alcance y verificación

Se admiten el intervalo de 20 ms, fin automático y perfil A2 observados.
La cantidad de muestras es variable: no condiciona la descarga de A2.
Los formatos desconocidos no producen un resultado MVV completo.
La parada manual envía `1B`, espera `04` y conserva sólo la curva incompleta.
Antes de cada captura de paciente se leen identidad y condiciones del equipo,
sin escribir correcciones ni reaplicar BTPS. Un watchdog de 30 s limita una
sesión que no termine; no calcula ni certifica un intervalo fisiológico.

`tests/test_mir_mvv.py` comprueba reproducción exacta, curva/base, fin automático,
interrupción sin resultado antiguo, formatos inválidos, cambios MVV → MVV
interrumpida → SVC, worker, selección de controlador, guardado, reapertura,
exportación e informe. Las condiciones de paciente de las pruebas automatizadas
son una composición explícita de capturas, no una sesión física nueva.

Verificación del 02/12: **328 pruebas aprobadas** en la suite completa
(`QT_QPA_PLATFORM=offscreen …/espirometro/.venv/bin/python -m unittest discover -s tests -q`).
La comparación local conserva igualdad de MVV, curva byte por byte y hashes
de los archivos originales sin cambios. Los artefactos de comprobación están
en `tmp/mir-mvv-20261202/` (no versionados).

Queda pendiente contrastar el resultado MVV de una adquisición física desde
NeumoFlow con la descarga corregida descrita abajo.
Esta evidencia de una maniobra no establece exactitud clínica ni reconstruye
la fórmula interna de cálculo MVV del firmware.

## Corrección tras adquisición física de NeumoFlow (23:17)

El registro `minispir-20261203T021737Z-55135db6.jsonl` muestra fin automático
`04 00 00` a los 12,093 s con **541 muestras** de 20 ms (curva de 10,82 s).
La condición inicial de exactamente 500 muestras era incorrecta: clasificó la
maniobra como incompleta y omitió A2. La corrección usa el fin nativo como señal
de finalización y admite una cantidad variable de muestras. Conserva el rechazo
de A2 inválido y la ausencia de resultado al interrumpir manualmente.

El fixture `mir_mvv_neumoflow_20261202.json` conserva identificación y adquisición
real hasta el fin, sin ficha de paciente ni A2 inventado. La prueba de regresión
añade explícitamente un A2 de Winspiro como doble de prueba para verificar que
ahora se solicita la descarga. Ese valor no se atribuye a la maniobra real.
La curva original está guardada, pero su MVV no se descargó; se requiere otra
adquisición para contrastar el resultado físico con la corrección aplicada.
Tras la corrección pasan las **125 pruebas MIR**, incluida la regresión con
la secuencia real de 541 muestras.

# Exportación HL7

En **Estudio → Sumario → Exportar HL7** se guarda el estudio actual en un
archivo `.hl7`. El texto del informe se guarda antes de exportar. No hace
falta conectar el espirómetro.

## Perfil NeumoFlow

- HL7 **v2.5.1**, mensaje **ORU^R01^ORU_R01**; un paciente y un estudio por archivo.
- UTF-8 sin BOM; `MSH-18=UNICODE UTF-8`; segmentos terminados en CR.
- PID: identificador estable de la ficha, DNI cuando existe, apellido, nombre,
  fecha de nacimiento y sexo (`U` cuando no está declarado).
- OBR: panel de función pulmonar LOINC `81458-2`, identificador estable del
  estudio y fecha de adquisición. SFT identifica el programa y su versión.
- OBX numéricos: los mismos valores seleccionados del sumario FVC/SVC/MVV.
  `OBX-4` identifica tipo y fase (`FVC.PRE`, `SVC.POST`, etc.).
- Referencias disponibles como observaciones separadas: identificadores locales con sufijos `.PRED`
  (predicho), `.PCT` (% del predicho), `.LLN` y `.Z`. Los valores ausentes se
  omiten, nunca se sustituyen por cero. FEV1/FVC se expresa en porcentaje.
- Unidades UCUM: `L`, `L/s`, `L/min`, `%`, `{breaths}/min`, `s`, `1`, `cm`, `kg`.
- Altura, peso, equipo, versión, referencias e informe escrito. Cada línea del
  informe tiene su OBX TX con subidentificador consecutivo; se conservan líneas
  vacías. Los separadores HL7 en textos se escapan.
- Se conservan los decimales numéricos disponibles, independientemente del
  redondeo visual. No se vuelven a aplicar correcciones a las mediciones.
- Estado **preliminar** (`OBR-25=P`, `OBX-11=P`): exportar no equivale a finalizar
  ni firmar un informe. `MSH-11=P` identifica procesamiento de producción.
- Fecha de adquisición con zona sólo si la fecha almacenada ya la incluye;
  no se inventa una zona para registros históricos. Fecha de exportación con
  la zona local de la máquina. Cada exportación tiene un identificador de
  mensaje nuevo de hasta 20 caracteres; el identificador del estudio se conserva.
  Las fracciones de segundo tienen como máximo cuatro decimales, según DTM.

## Códigos de resultados

Se usa **LOINC** como codificación principal (`LN` en CE.3), con su nombre
oficial. El identificador y nombre propios se conservan en CE.4–6 como
codificación alternativa `99NEUMOFLOW`. Los datos sin correspondencia verificada
se conservan exclusivamente con código local. No se asigna el mismo código al
valor medido, al predicho, al porcentaje ni al z-score.

| Resultado | PRE | POST |
|---|---|---|
| FVC | [19876-2](https://loinc.org/19876-2) | [19874-7](https://loinc.org/19874-7) |
| FVC % predicho | [19871-3](https://loinc.org/19871-3) | [19873-9](https://loinc.org/19873-9) |
| FEV1 | [20157-4](https://loinc.org/20157-4) | [20155-8](https://loinc.org/20155-8) |
| FEV1/FVC | [19926-5](https://loinc.org/19926-5) (genérico) | [69970-2](https://loinc.org/69970-2) |
| FEF 25–75 | [69972-8](https://loinc.org/69972-8) | [69973-6](https://loinc.org/69973-6) |
| MVV | [20163-2](https://loinc.org/20163-2) | [20160-8](https://loinc.org/20160-8) |

Los códigos genéricos conservan la fase en `OBX-4`; no se afirma que el propio
LOINC distinga PRE/POST. Los otros códigos verificados son:

| Resultado | LOINC |
|---|---|
| FVC predicho | [19869-7](https://loinc.org/19869-7) |
| FEV1 predicho / % predicho | [20149-1](https://loinc.org/20149-1) / [20152-5](https://loinc.org/20152-5) |
| FEV1/FVC predicho | [19925-7](https://loinc.org/19925-7) |
| FEF 25–75 predicho | [69971-0](https://loinc.org/69971-0) |
| PEF | [33452-4](https://loinc.org/33452-4) |
| SVC (capacidad vital por espirometría) | [19866-3](https://loinc.org/19866-3) |
| IC / IC % predicho | [19852-3](https://loinc.org/19852-3) / [19855-6](https://loinc.org/19855-6) |
| ERV | [19924-0](https://loinc.org/19924-0) |
| Frecuencia respiratoria durante MVV | [19841-6](https://loinc.org/19841-6) |
| Altura / peso | [8302-2](https://loinc.org/8302-2) / [29463-7](https://loinc.org/29463-7) |
| Informe de espirometría | [18759-1](https://loinc.org/18759-1) |

Mapa y nombres oficiales en `app/hl7_codes.py`, revisados contra las páginas
LOINC el 10/12/2026. LIN, z-score y otros valores sin correspondencia verificada
siguen como códigos locales. No se reutilizan códigos genéricos de capacidad
vital para EVC/IVC, que tienen un significado más específico.

La autoridad de los identificadores es el namespace `NeumoFlow`; se conserva
el UUID de transferencia de paciente y estudio cuando existe. El DNI es un
identificador adicional, nunca sustituye ese UUID. La institución receptora
debe acordar la autoridad y su correspondencia con sus propias fichas,
las versiones y los campos necesarios antes de integrarlo.
No se envía por red ni se adjuntan PDF, imágenes de firma o muestras de curvas.

## Validación

Las pruebas usan **hl7apy 1.3.5**, lector independiente, para interpretar y
validar mensajes ORU_R01 de FVC/SVC/MVV, incluyendo datos ausentes y caracteres
especiales. También comprueban los códigos, las fases, las unidades, la
precisión numérica y la preservación del estudio. El lector comprueba la
estructura HL7; no certifica las correspondencias clínicas LOINC ni garantiza
compatibilidad con cualquier perfil institucional.

Se instala para pruebas/compilación mediante `requirements-build.txt`; no es
necesario para exportar desde la aplicación. Ejecución:

```sh
QT_QPA_PLATFORM=offscreen PYTHONPATH=.:tests python -m unittest test_hl7_export -v
```

El archivo HL7 es para intercambio de resultados. Para restaurar estudios con
curvas y sus datos originales, usar los paquetes **`.espiro`** existentes.
No sustituye una copia completa de la base y configuración.

Fuentes del perfil: [HL7 v2.5.1, control y codificación](https://hl7.eu/HL7v2x/v251/std251/ch02.html)
y [resultados ORU/OBX](https://hl7.eu/HL7v2x/v251/std251/ch07.html).

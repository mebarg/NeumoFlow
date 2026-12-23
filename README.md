# NeumoFlow

Aplicación de escritorio en Python y PySide6 para espirometría, con una interfaz
de controladores para CPFS/D USB, MIR MiniSpir II y MIR Spirobank II New.

La adquisición está separada por equipo. Ver
[controladores de espirómetros](docs/controladores-espirometros.md) para agregar
instrumentos sin modificar la sesión, los gráficos ni los informes. La selección
del equipo está en **Configuración → Espirómetro**.
Los controladores [MIR MiniSpir II](docs/mir-minispir.md) y
[MIR Spirobank II New](docs/controladores-espirometros.md) admiten FVC,
[SVC espiratoria e inspiratoria](docs/mir-svc.md) y [MVV automática](docs/mir-mvv.md).
Ambos permiten verificar y ajustar la calibración por USB con una jeringa de 3 L.
El Spirobank también admite mediciones y verificación por Bluetooth.
En Windows falta comprobar el enlace con el equipo físico.
Las funciones MIR siguen en validación y no cuentan con liberación clínica.

Incluye mediciones FVC, SVC y MVV, estudios PRE/POST, historial y tendencias,
referencias configurables por parámetro, informes PDF e importación de estudios
BreezeSuite `.cow` y bases Winspiro `.wdb`/`.wsp` de formato Jet compatible.
Los estudios propios se intercambian mediante `.espiro`.

La puesta a cero se realiza al preparar el equipo para el estudio y se conserva
al alternar FVC, SVC, MVV, sumario y PRE/POST. Si aparece deriva o flujo con el
sensor en reposo, se puede repetir con **Flujo cero**, fuera de una captura.
Cambiar de estudio, reconectar el equipo o salir a calibración requiere preparar
una nueva sesión; el cero no se reutiliza después de cerrar la conexión.
Si la calibración no es del día, el estudio muestra una línea roja abajo a la
derecha con la fecha de la última calibración, sin abrir un aviso emergente.
El aviso se oculta cuando la calibración está actualizada.

La interfaz se adapta a pantallas de 1366×768, con desplazamiento en el sumario,
la configuración y las tendencias cuando falta altura. En los gráficos de
z-score, PRE usa círculos rellenos y POST círculos de contorno, también al imprimir.
En FVC, la fecha y hora del estudio se muestran debajo de los botones de captura.
La franja junto a PRE/POST reserva un recuadro ancho para el estado de captura.

Las capturas FVC incluyen una [revisión orientativa de calidad por parámetro](docs/tabla-etapas-fvc.md#revisión-de-calidad-por-parámetro),
con tramos sospechosos marcados. El tilde **Incluir** controla qué maniobras
aportan los resultados al sumario y al informe.

La imagen de firma se configura en **Configuración → Informe → Firma del informe**.
La última página reserva un recuadro de 28 mm de alto y el 30 % del ancho útil
abajo a la derecha, sobre el pie. Al guardar el PDF podés incluir la imagen
centrada y a escala o dejar el recuadro libre para firmar a mano. El texto usa
todo el ancho por encima del recuadro y continúa a su izquierda.

## Ejecutar desde las fuentes

Crear un entorno con Python compatible con las dependencias (Python 3.12 de
64 bits es la versión utilizada para el empaquetado Windows):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.main
```

Para probar una ventana sin maximizar: `python -m app.main --window-size 1366x768`.
El tamaño corresponde al área interior de la aplicación. Para simular el espacio
útil de un monitor de 1366×768 dejando lugar al marco y la barra de tareas, usar
`python -m app.main --window-size 1366x690`.

En Windows, consultar [las instrucciones de empaquetado](packaging/README.md).
El instalador Windows incluye la preparación del dispositivo USB; su prueba en
una instalación limpia sigue pendiente según la documentación del paquete.
Para Linux Mint 21.2 Victoria x64, consultar [el generador de paquetes DEB](packaging/linux/README.md).
La compilación debe realizarse en Mint 21.x o Ubuntu 22.04; las pruebas del
instalador con escritorio y USB en Mint siguen pendientes.

## Actualizaciones

Desde la versión 1.0.21, NeumoFlow consulta la última publicación estable de
GitHub una vez al día mientras está en la lista de pacientes. Podés aplazar
el aviso 24 horas u omitir una versión. En **Configuración → Actualizaciones**
podés consultar manualmente, incluso si omitiste la versión o desactivaste
la búsqueda automática. Sin conexión podés seguir usando el programa.

Al pulsar **Descargar actualización**, el programa guarda el instalador en
una subcarpeta de Descargas y comprueba su tamaño y SHA-256 con los datos de
GitHub. **Abrir instalador** lo vuelve a comprobar antes de abrirlo. Cerrá
NeumoFlow antes de completar la instalación. Las consultas y descargas no
incluyen información de pacientes ni del equipo de medición.

## Datos y calibración

La base de pacientes y la configuración se guardan fuera del código:

- Linux: `${XDG_DATA_HOME:-~/.local/share}/espirometro`.
- Windows: `%LOCALAPPDATA%\Espirometro`.

La calibración incluida es neutra, con fecha «pendiente». Cada equipo necesita
su calibración con jeringa y los datos ambientales antes de efectuar estudios.
Este repositorio no contiene bases de pacientes, exportaciones clínicas,
capturas USB ni calibraciones del equipo de desarrollo.

Las capturas FVC CPFS que no producen parámetros conservan un registro técnico
JSON en `capture-diagnostics`, dentro de esa carpeta de datos. Incluye señal
cruda, flujo procesado, cero, umbral y ambiente, sin nombre ni identificadores
del paciente o estudio. Sirve para investigar el rechazo; no añade una maniobra
a la tabla ni al informe. El umbral se verifica en el tramo espiratorio hasta
el pico de flujo, evitando exigir coincidencia entre el ADC crudo y el pico
filtrado, que puede estar retrasado.

## Pruebas

Desde la raíz del proyecto, con las dependencias instaladas:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -q
```

Las pruebas de referencia y de señal incluyen tablas de comparación y señales
de banco sin datos filiatorios. Las pruebas de software no equivalen a una
validación clínica o regulatoria del equipo.

## Documentación

- [Ecuaciones de referencia](docs/ecuaciones-referencia.md).
- [Importación y exportación](docs/importacion-estudios.md).
- [Exportación HL7 y códigos LOINC](docs/exportacion-hl7.md).
- [SVC y MVV](docs/svc-mvv.md).
- [Tabla FVC](docs/tabla-etapas-fvc.md).
- [Historial y tendencias](docs/tendencia-paciente.md).
- [Instalador Windows](packaging/README.md).
- [Publicación automática de instaladores en GitHub](docs/publicar-versiones.md).

## Licencia

Copyright © 2026 Mario Berazategui.

El código propio de NeumoFlow se distribuye bajo la [GNU Affero General
Public License, versión 3 exclusivamente](LICENSE) (`AGPL-3.0-only`).
Podés usarlo, modificarlo y redistribuirlo, incluso comercialmente, bajo
sus condiciones. Se ofrece sin garantía en la medida permitida por la ley.

Al distribuir una versión modificada cubierta por la licencia, mantené los
avisos y la misma licencia. Al distribuir binarios, facilitá el código fuente
correspondiente conforme a la sección 6. Si tu versión modificada admite
interacción remota por red, ofrecé de manera visible a esos usuarios acceso
gratuito al código fuente correspondiente conforme a la sección 13.

El [repositorio de NeumoFlow](https://github.com/mebarg/NeumoFlow) incluye
el código y los scripts de compilación. Para las versiones publicadas con
esta licencia, consultá la etiqueta correspondiente a cada instalador.

La licencia del código propio no cambia las condiciones de las dependencias,
los datos, las imágenes ni otros materiales de terceros.

## Recursos de terceros

Las [fotografías de los equipos](app/data/devices/SOURCES.md) pertenecen a
sus respectivos titulares.

Las tablas GLI conservan su [aviso de atribución y licencia](app/data/GLI-NOTICE.txt).
El paquete USB conserva su [documentación y procedencia](packaging/windows-usb/README.md).
Las dependencias conservan sus respectivas licencias.

This material contains content from LOINC (http://loinc.org). LOINC is copyright
© Regenstrief Institute, Inc. and the Logical Observation Identifiers Names and
Codes (LOINC) Committee and is available at no cost under the license at
http://loinc.org/license. LOINC® is a registered United States trademark of
Regenstrief Institute, Inc.

`app/data/lup1.cfg` es la tabla de forma procedente de una instalación de
BreezeSuite, mantenida para el procesamiento CPFS actual. Su inclusión no
constituye una afirmación de que se haya obtenido autorización para
redistribuirla. No se incluye código fuente original ni ejecutables de Breeze.

Este repositorio contiene la aplicación y los archivos necesarios para
mantenerla y empaquetarla. Los materiales de investigación y el historial del
repositorio de trabajo se conservan por separado.

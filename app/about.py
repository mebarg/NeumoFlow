"""In-app description of the implemented desktop application."""
from html import escape
from pathlib import Path
import sys


# Función: Genera la ayuda integrada de funciones, equipos, referencias, almacenamiento y licencias,
#     escapando la versión antes de interpolarla.
# Parámetros:
#   version: Cadena de versión real que se desea mostrar.
# Devuelve: Cadena HTML para la pestaña Sobre; no abre enlaces ni envía correo.
def about_html(version):
    license_url = (Path(__file__).resolve().parents[1] / 'LICENSE').as_uri()
    source = 'https://github.com/mebarg/NeumoFlow'
    if getattr(sys, 'frozen', False):
        source += '/tree/v' + escape(version)
    return f"""
    <h1>NeumoFlow</h1>
    <p><b>Versión {escape(version)}</b><br>
    Aplicación de escritorio para adquisición, revisión e informes de función
    respiratoria, disponible para Linux y Windows.</p>
    <p><b>Contacto:</b> <a href="mailto:mebarg@gmail.com">mebarg@gmail.com</a></p>

    <h2>Pacientes y estudios</h2>
    <p>Registro y búsqueda de pacientes, antecedentes de estudios y mediciones
    organizadas en fases PRE y POST. Un mismo estudio puede contener
    <b>FVC</b> (espirometría forzada), <b>SVC</b> (capacidad vital lenta) y
    <b>MVV</b> (ventilación voluntaria máxima).</p>
    <p>Las maniobras se conservan individualmente, con sus resultados y curvas.
    La casilla <b>Incluir</b> determina qué maniobras participan del sumario;
    en FVC se elige además cuál imprimir en cada fase. Es posible revisar
    maniobras excluidas y borrarlas con <b>Borrar excluidas</b>. La vista compacta
    o ampliada permite elegir el detalle de las tablas.</p>

    <h2>Equipos y adquisición</h2>
    <p>Conexión USB con <b>CPFS/D</b> y <b>MIR MiniSpir II</b>, con detección
    automática de equipos compatibles. La adquisición se habilita cuando el
    equipo está preparado; la revisión de estudios guardados no requiere
    conectarlo.</p>
    <p>Con CPFS/D, NeumoFlow procesa las señales adquiridas para calcular flujos,
    volúmenes y parámetros, usando la calibración y las condiciones ambientales
    del estudio. Con MiniSpir se recuperan los resultados calculados por el
    instrumento y sus curvas; se conservan sus correcciones internas y no se
    vuelve a aplicar BTPS. Cada registro conserva la procedencia disponible
    del equipo y del procesamiento. La calibración y el flujo cero se gestionan
    según las posibilidades de cada equipo.</p>

    <h2>Qué muestra cada prueba</h2>
    <p><b>FVC:</b> curvas flujo/volumen y volumen/tiempo; FVC, FEV1, FEV1/FVC,
    PEF y FEF25–75, entre otros parámetros disponibles. Se comparan las fases
    PRE/POST y las maniobras incluidas. Las ramas inspiratorias se conservan
    cuando están disponibles en la adquisición.</p>
    <p><b>SVC:</b> registro de respiración tranquila y maniobra lenta máxima,
    con estimación automática del inicio del esfuerzo. Se muestran SVC, IC,
    ERV y parámetros de respiración cuando la señal o los resultados del equipo
    permiten obtenerlos. La referencia IC/ERV puede revisarse en las curvas
    compatibles. Inspiración se dibuja hacia abajo y espiración hacia arriba.</p>
    <p><b>MVV:</b> curva volumen/tiempo y ventilación voluntaria máxima en L/min.
    CPFS/D utiliza el intervalo seleccionado de 12 o 15 segundos; MiniSpir
    utiliza la finalización y el resultado del instrumento. Una captura
    incompleta no se presenta como una MVV completa.</p>

    <h2>Predichos y referencias</h2>
    <p>Las ecuaciones se seleccionan por parámetro. Para FVC, FEV1 y FEV1/FVC
    están disponibles <b>GLI Global 2022</b> y <b>GLI-2012</b>; FEF25–75 usa
    GLI-2012. GLI Global no requiere etnia; GLI-2012 utiliza la etnia registrada.
    Cada estudio nuevo conserva la selección de referencias con la que se creó.</p>
    <p><b>PEF:</b> NHANES III / Hankinson 1999, de 8 a 80 años, con predicho,
    porcentaje, LIN y z-score derivados de las tablas publicadas. Requiere etnia
    caucásica, afroamericana o mexicano-americana declarada; sin etnia o para
    grupos no contemplados, las referencias de PEF se muestran como «–».
    No se asigna una etnia automáticamente y las referencias originales de
    estudios importados se conservan.</p>
    <p>Para SVC puede usarse el predicho de FVC (sin trasladar su LIN ni z-score)
    o <b>GLI 2021 de volúmenes</b>; IC y ERV también pueden usar GLI 2021.
    Este modelo se aplica de 5 a 80 años y a ascendencia europea. MVV dispone
    de las referencias Polgar, Zapletal2 e ITS implementadas para Breeze,
    con predicho y porcentaje, según el dominio de cada modelo.</p>
    <p>Cuando hay una referencia compatible se muestran predicho, porcentaje,
    límite inferior de normalidad (LIN) y z-score, según lo que permita el
    modelo. Los porcentajes se redondean al entero más cercano al mostrarlos;
    los cálculos conservan sus decimales. Los datos personales necesarios
    incluyen sexo, fecha de nacimiento y talla del estudio. Si se corrige la
    ficha, las referencias del estudio abierto se actualizan sin repetir
    la maniobra ni alterar los resultados adquiridos.</p>
    <p>La <b>curva teórica gris de flujo/volumen</b> combina la FVC predicha del
    estudio con PEF y flujos puntuales ECCS/ERS 1993. Es una guía gráfica
    espiratoria: esos flujos auxiliares no reemplazan las referencias de las
    tablas ni intervienen en la interpretación. Se dibuja de 18 a 70 años,
    para hombres de 155–195 cm y mujeres de 145–180 cm; entre 18 y 25 años
    usa los flujos de 25 años. Los puntos se unen por segmentos y el pico
    se sitúa al 10 % de la FVC como convención del dibujo. La línea no
    representa el LIN ni predice la rama inspiratoria.</p>

    <h2>Sumario, seguimiento e informes</h2>
    <p>El Sumario reúne los resultados incluidos, referencias, z-scores y
    gráficos de las pruebas disponibles. En pantallas amplias, la tabla ocupa
    media anchura con los z-scores al lado; en pantallas pequeñas se disponen
    uno debajo del otro para conservar la legibilidad de las columnas.
    El editor de informe se abre y se
    contrae para dar más espacio a las curvas; su texto se conserva y se imprime
    también cuando el editor está contraído. La sección Tendencia y la comparación
    de estudios permiten revisar la evolución de FVC, SVC y MVV.</p>
    <p>La interpretación automática propone un texto editable con los resultados
    disponibles de FVC, SVC y MVV. En FVC puede describir el patrón aunque haya
    pocas maniobras o limitaciones de aceptabilidad y repetibilidad: lo identifica
    como orientativo y detalla esas limitaciones. Requiere valores de FVC y FEV1
    coherentes y referencias con límites normales; no los inventa si faltan.
    La interpretación se presenta primero y las limitaciones debajo. Si hay
    valores PRE y al menos una maniobra POST incluida, se calcula la respuesta
    broncodilatadora con los parámetros disponibles y sus predichos, aunque la
    calidad sea limitada; esa limitación se deja indicada en las observaciones.
    En importaciones de Breeze con predicho y desviación estándar válidos, puede
    orientar el patrón comparando los residuos estandarizados con −1,645 aunque
    falte el LIN histórico. Se identifica esta limitación y se conservan las
    referencias originales, sin sustituirlas por GLI.
    Sus comprobaciones dependen de los datos y
    del perfil de calidad disponible; incluir una curva no certifica su calidad
    ATS/ERS. El profesional revisa las maniobras y el informe antes de emitirlo.</p>
    <p>La impresión y la exportación PDF presentan cada prueba en su propia
    página, con identificación del paciente, encabezado, tabla y gráficos.
    El informe escrito aparece al final de la última prueba y continúa en
    páginas adicionales si hace falta. Encabezado, papel y márgenes son
    configurables; el pie indica referencias, equipo y versión de NeumoFlow.</p>
    <p>En Configuración → Informe se puede cargar una imagen de firma y elegir
    si se incluye por defecto. Al guardar cada PDF se puede activar o desactivar
    su inclusión. El recuadro de firma queda abajo a la derecha de la última página,
    encima del pie. Si incluís la imagen, se centra sin deformarse. Si la omitís,
    el espacio queda libre para firmar a mano. La imagen queda guardada dentro
    de la configuración local, sin depender del archivo original.</p>

    <h2>Importación, exportación y conservación</h2>
    <p>Se importan estudios de <b>Breeze</b> (archivos COW compatibles) y
    <b>Winspiro</b> (bases WDB/WSP compatibles), con vista previa y revisión de
    duplicados. Breeze incorpora las maniobras FVC de los formatos admitidos;
    Winspiro también permite recuperar SVC y MVV. Se conservan los resultados,
    curvas y referencias originales disponibles, sin recalcular las mediciones
    ni aplicar BTPS otra vez. En Winspiro, las maniobras marcadas como
    Aceptable o Mejor se incluyen inicialmente; las demás se importan excluidas.</p>
    <p>Los archivos <b>.espiro</b> permiten trasladar estudios entre instalaciones
    de NeumoFlow, incluidos estudios previamente importados, con pacientes,
    resultados, curvas, informes y procedencia. No sustituyen una copia completa
    de la configuración de la instalación.</p>
    <p>En Sumario, <b>Exportar HL7</b> guarda un archivo <b>.hl7</b> HL7 v2.5.1
    ORU^R01 con resultados incluidos FVC/SVC/MVV, fases PRE/POST, referencias
    disponibles e informe escrito. Usa códigos LOINC verificados, unidades UCUM
    y códigos locales para los datos sin correspondencia verificada; su
    integración debe acordarse con el sistema receptor. No incluye curvas ni
    sustituye el paquete .espiro para conservar un estudio completo.</p>
    <p>Los datos se guardan en una base SQLite local, separada de los archivos del
    programa. Instalar una actualización conserva esa base. La adquisición,
    los cálculos y la revisión funcionan sin conexión a Internet.</p>

    <h2>Licencia y código fuente</h2>
    <p>Copyright © 2026 Mario Berazategui. El código propio de NeumoFlow se
    distribuye bajo la GNU Affero General Public License, versión 3 exclusivamente
    (AGPL-3.0-only). Podés modificarlo y redistribuirlo bajo sus condiciones.
    Se ofrece sin garantía en la medida permitida por la ley. Los materiales
    de terceros conservan sus propias condiciones.</p>
    <p><a href="{escape(license_url)}">Licencia incluida</a> ·
    <a href="https://www.gnu.org/licenses/agpl-3.0.html">Licencia en línea</a> ·
    <a href="{source}">Código fuente de NeumoFlow</a></p>

    <h2>Tecnología y fuentes</h2>
    <p>This material contains content from LOINC (http://loinc.org). LOINC is
    copyright © Regenstrief Institute, Inc. and the Logical Observation
    Identifiers Names and Codes (LOINC) Committee and is available at no cost
    under the license at http://loinc.org/license. LOINC® is a registered United
    States trademark of Regenstrief Institute, Inc.</p>
    <p>Desarrollado en Python con interfaz Qt/PySide6. Utiliza controladores
    separados por equipo, almacenamiento SQLite y generación local de PDF.
    GLI-2012 se calcula mediante pyspiro; GLI Global 2022 y GLI 2021 de volúmenes
    utilizan motores locales con coeficientes publicados.</p>
    <p>Referencias de los modelos:
    <a href="https://doi.org/10.1164/rccm.202205-0963OC">GLI Global 2022</a>;
    <a href="https://doi.org/10.1183/09031936.00080312">GLI-2012</a>;
    <a href="https://doi.org/10.1183/13993003.00289-2020">GLI 2021 de volúmenes</a>;
    <a href="https://www.vectracor.com/wp-content/uploads/2023/08/OBS-690002-Office-Medic-Users-Manual-Universal-Smart-Rev.-J.pdf">flujos ECCS/ERS 1993 (manual Office Medic, págs. 40–41)</a>.</p>
    """

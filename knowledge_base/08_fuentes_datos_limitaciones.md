# Fuentes de datos, calidad del dato y limitaciones

Documento técnico del propio sistema sobre el origen de los datos y su fiabilidad.

## Fuentes utilizadas

- **Trenalia** (trenalia.org/api): API pública sin clave con trenes de larga y media distancia, retraso y retraso
  proyectado, incidencias de Renfe Cercanías, Rodalies y ADIF, alertas inferidas y riesgos meteorológicos. Límite de
  120 peticiones por minuto. Obliga a citar su campo de atribución.
- **RadarDeTrenes** (radardetrenes.com/api/v1): API pública sin clave con la flota en circulación (incluido
  Cercanías), el retraso y las **unidades de material rodante** de cada tren.
- **Simulador local** (modo demo): genera datos sintéticos con la misma estructura, claramente marcados como
  simulados, para demostraciones sin conexión y para las pruebas automáticas.

## Limpieza y normalización

Se descartan posiciones fuera de España y valores de retraso fuera del rango plausible (−15 a 720 minutos), se
normaliza el producto a grupos comunes, se fusionan las fuentes por número de tren, se clasifica la causa de cada
incidencia por reglas sobre el texto y se asigna una zona operativa por proximidad a los grandes nodos de la red.

## Limitaciones conocidas

- Las posiciones y retrasos son **estimaciones** publicadas con cierto desfase; no son aptas para la seguridad
  ferroviaria.
- No todos los trenes publican sus unidades de material rodante.
- Las averías por unidad no son un dato público: el sistema usa como aproximación los saltos de retraso y las
  averías mencionadas en avisos que identifican el tren.
- La causa de las incidencias se infiere del texto; puede ser incompleta o ambigua, por eso se indica la confianza.
- El histórico se acumula desde que el sistema está en marcha: los rankings y modelos mejoran con el tiempo.

## Frescura del dato

El panel de monitorización muestra la antigüedad del último dato válido de cada fuente. Si una fuente falla, el
sistema conserva la última información y lo indica; si no hay datos al arrancar, puede activar el modo demo.

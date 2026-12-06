# Protocolo de gestión de retrasos

Documento didáctico. Define cómo el centro de control clasifica los retrasos y qué actuaciones se recomiendan
según su magnitud y su patrón (puntual o propagado).

## Umbrales de retraso

- **Puntual / en hora**: menos de 5 minutos. No requiere actuación.
- **Retraso leve**: de 5 a 14 minutos. Seguimiento en el panel; se informa a viajeros en estaciones afectadas.
- **Retraso severo**: de 15 a 59 minutos. Revisar la causa, valorar afección a enlaces y a trenes que comparten vía.
- **Retraso grave**: 60 minutos o más. Activa la información reforzada a viajeros y los derechos de asistencia
  e indemnización (ver documento 06).

## Retraso puntual frente a retraso propagado

Un retraso es **puntual** cuando afecta a un tren aislado (por ejemplo, por una incidencia a bordo o una espera en
estación). Es **propagado** cuando varios trenes cercanos acumulan retraso a la vez: suele indicar un problema de
infraestructura, una incidencia que obliga a circular por vía única o una saturación de la regulación. El centro
considera propagado un grupo de tres o más trenes con al menos 10 minutos de retraso situados a menos de 35 km
entre sí. Ante un retraso propagado se debe buscar primero una incidencia de infraestructura o meteorológica en la
zona antes de atribuirlo al material rodante.

## Retraso anómalo

Se considera anómalo un retraso muy superior al habitual de su grupo de producto en ese momento (z-score robusto
mayor que 3,5 y al menos 15 minutos). Un AVE con 20 minutos cuando el resto de la alta velocidad circula en hora es
más relevante que un Cercanías con 20 minutos en un núcleo saturado. La actuación recomendada es comprobar si hay
un salto de retraso reciente, revisar las incidencias cercanas y verificar si el tren comparte material con otros
servicios que puedan verse afectados en su siguiente rotación.

## Salto de retraso

Un salto de retraso es un incremento de 8 minutos o más entre dos observaciones consecutivas separadas como máximo
20 minutos. Suele corresponder a una detención no prevista: avería del tren, incidencia en la vía, atención a un
viajero o regulación. Si el tren publica sus unidades de material rodante, el salto se registra como evento de esas
unidades para el seguimiento de fiabilidad (documento 03).

## Actuaciones ante retrasos severos

1. Identificar la causa más probable con la información disponible (incidencias activas, avisos meteorológicos,
   eventos del material).
2. Estimar qué otros trenes se verán afectados: los que se aproximan a la zona, los que comparten línea y los que
   enlazan con el tren retrasado.
3. Informar a los viajeros del tren y de las estaciones afectadas con la previsión actualizada.
4. Si el retraso supera los 60 minutos, aplicar los derechos de asistencia de los viajeros.
5. Registrar la incidencia para el análisis posterior de puntualidad.

La decisión de regular la circulación (adelantamientos, cambios de vía, supresiones) corresponde siempre al puesto
de mando responsable de la línea; el asistente solo aporta análisis y estimaciones.

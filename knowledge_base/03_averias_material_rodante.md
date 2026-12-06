# Averías de material rodante y seguimiento de unidades

Documento didáctico sobre la actuación ante averías de trenes y el seguimiento de la fiabilidad de las unidades
(los "coches" o composiciones identificadas por serie y número, por ejemplo 103012 = serie 103, unidad 012).

## Identificación de unidades

Cada tren en circulación puede publicar una o varias unidades de material rodante. Las tres primeras cifras indican
la serie (por ejemplo 100, 102, 103, 112 en alta velocidad; 120, 130, 730 en Alvia; 449 y 599 en media distancia;
446, 447, 450, 463, 465 en cercanías). Una misma unidad realiza varios servicios al día (rotación), por lo que un
problema técnico puede repercutir en trenes posteriores.

## Actuación ante la avería de un tren

1. Confirmar la ubicación del tren y si queda detenido en plena vía o en estación.
2. Evaluar la afección a otros trenes del tramo (ver estimación de impacto en el documento 02).
3. Si el tren no puede continuar, valorar el auxilio con otra unidad o el transbordo de viajeros, priorizando su
   seguridad y asistencia.
4. Informar a los viajeros de la previsión y de las alternativas.
5. Registrar la unidad afectada para el seguimiento de fiabilidad y comunicarlo al área de mantenimiento.

## Evacuación y transbordo

La evacuación de un tren detenido en plena vía solo se realiza con autorización del puesto de mando y garantizando
que no circulan trenes por las vías adyacentes. Es preferible trasladar a los viajeros a otro tren o llevar el tren
hasta una estación siempre que sea posible. Debe prestarse especial atención a personas con movilidad reducida.

## Indicadores de fiabilidad de una unidad

El centro registra como **evento** de una unidad cada salto de retraso de 8 minutos o más y cada avería reportada en
un aviso que identifique el tren. Con ellos calcula los eventos por cada 100 horas de servicio y los compara con la
tasa de su serie. Una unidad con una tasa muy superior a la de su serie (por ejemplo, más del doble) debe revisarse
aunque sus retrasos individuales sean moderados.

## Predicción de averías

El riesgo de avería de cada unidad se estima con un modelo bayesiano Gamma-Poisson: la tasa de eventos por hora de
servicio de la unidad se "encoge" hacia la tasa de su serie cuando hay pocas horas observadas, para no sobrerreaccionar
con poco histórico. La probabilidad de al menos un evento en las próximas 4 horas de servicio es 1 − e^(−λ·4).
Riesgo ALTO a partir del 50 %, MEDIO entre el 20 % y el 50 %. La predicción es un apoyo para priorizar revisiones de
mantenimiento; no es un diagnóstico técnico.

## Pérdida de tiempo progresiva

Un tren que pierde tiempo de forma continuada sin incidencia en la vía (tendencia positiva de retraso) puede
indicar una degradación de prestaciones del material (tracción, frenos, puertas). Es un precursor útil: el modelo
de predicción de retrasos incluye la tendencia y el historial de eventos de la unidad como factores.

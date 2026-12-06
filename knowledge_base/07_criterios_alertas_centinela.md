# Criterios de alerta del agente centinela

Documento técnico del propio sistema: define qué situaciones generan alertas automáticas, su severidad y cómo se
priorizan.

## Tipos de alerta

- **retraso_anomalo**: retraso con z-score robusto > 3,5 respecto a su grupo de producto y al menos 15 minutos.
  Severidad 3 si supera 45 minutos.
- **salto_retraso**: incremento de 8 minutos o más entre observaciones consecutivas. Severidad 3 si supera 20 minutos.
- **retraso_propagado**: tres o más trenes con 10 minutos o más de retraso a menos de 35 km entre sí. Severidad 3 si
  son seis o más trenes o la media supera 30 minutos.
- **incidencia_multiservicio**: incidencia operativa de severidad 2 o superior que afecta a varias líneas o a tres o
  más trenes en su radio, o cualquier incidencia de severidad 3.
- **riesgo_meteo**: aviso meteorológico naranja o rojo en una zona con trenes circulando.

## Priorización

Las alertas se ordenan por severidad, después por tipo (incidencia multiservicio, retraso propagado, riesgo
meteorológico, salto de retraso, retraso anómalo) y por número de trenes implicados. Las doce primeras se
enriquecen con la causa probable, la estimación de impacto y el procedimiento recomendado de esta base documental.

## Ciclo de vida

Cada alerta tiene un identificador estable (por tipo, objeto y hora) para no duplicarla en ciclos sucesivos. Una
alerta que deja de detectarse se cierra automáticamente pasados 30 minutos.

## Responsabilidad

Las alertas son ayudas a la decisión. La persona operadora valida la situación con las fuentes oficiales antes de
actuar, y las acciones sobre la circulación las decide el puesto de mando.

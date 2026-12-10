-- Solo lectura. Horas expresadas explicitamente en America/Santiago.
-- Ejecutar antes de revisar la recuperacion; no modifica datos.
WITH objetivos (aviso_id, citacion_id) AS (
    VALUES (849052, 39703), (849088, 39707),
           (849090, 39713), (849092, 39711)
), diagnostico AS (
    SELECT o.aviso_id, o.citacion_id,
           n."USER_RECEIVER_ID_id" AS receptor_id,
           n."EP_NID_id" AS empresa_aviso,
           n."NOT_BHABILITADO", n."NOT_BREAD", n."NOT_CURL",
           n."NOT_FFECHAREGISTRO" AT TIME ZONE 'America/Santiago' AS creado_santiago,
           n."NOT_FFECHALEIDO" AT TIME ZONE 'America/Santiago' AS leido_santiago,
           c."PL_NID_id", c."SC_NID_id", c."CI_CTIPO", c."CI_CESTADO",
           COALESCE(
               n."NOT_BHABILITADO" = TRUE
               AND n."USER_RECEIVER_ID_id" = 1880
               AND n."EP_NID_id" = 1
               AND n."NOT_CURL" = '/pla_listone/' || c."PL_NID_id"::text
                                      || '?citacion=' || c.id::text
               AND c."EP_NID_id" = 1
               AND c."CI_CTIPO" = 'DESPACHO'
               AND c."SC_NID_id" = 76
               AND c."CI_CESTADO" = 'EN PROCESO'
               AND c."CI_BHABILITADO" = TRUE
               AND c."CI_BARCHIVADO" = FALSE
               AND c."CI_FFECHATERMINO" IS NULL
               AND EXISTS (
                   SELECT 1 FROM "USERS_EMPRESA" ue
                   WHERE ue."US_NID_id" = 1880 AND ue."EP_NID_id" = 1
               )
               AND EXISTS (
                   SELECT 1 FROM "ETAPA_LOG" el
                   JOIN "DETALLE_SECUENCIA" ds
                     ON ds."SC_NID_id" = el."SC_NID_id"
                    AND ds."ET_NID_id" = el."ET_NID_id"
                    AND ds."SE_BHABILITADO" = TRUE
                   WHERE el."CI_NID_id" = c.id AND el."EP_NID_id" = 1
                     AND el."SC_NID_id" = c."SC_NID_id"
                     AND el."ET_NID_id" = 266 AND el."EL_FFECHAFIN" IS NULL
                     AND el."EL_CACCION" = 'ENVIA_BODEGA_GUARDIA'
               )
               AND NOT EXISTS (
                   SELECT 1 FROM "ETAPA_LOG" el
                   WHERE el."CI_NID_id" = c.id AND el."EL_FFECHAFIN" IS NULL
                     AND (el."ET_NID_id" <> 266 OR el."SC_NID_id" <> c."SC_NID_id")
               )
               AND EXISTS (
                   SELECT 1 FROM "SYSLOGGER" l
                   WHERE l."EP_NID_id" = 1 AND l."LOG_CADD1" = c.id::text
                     AND l."LOG_COPERACION" = 'ENVIA_BOD_GUARDIA'
               )
               AND NOT EXISTS (
                   SELECT 1 FROM "SYSLOGGER" l
                   WHERE l."EP_NID_id" = 1 AND l."LOG_CADD1" = c.id::text
                     AND l."LOG_COPERACION" IN
                         ('ENVIA_GUARDIA_PORTERIA', 'AUTORIZA_INGRESO_PLANTA')
               ), FALSE
           ) AS sigue_pendiente
    FROM objetivos o
    LEFT JOIN "NOTIFICACION" n ON n.id = o.aviso_id
    LEFT JOIN "CITACION" c ON c.id = o.citacion_id
)
SELECT *, CASE
    WHEN NOT sigue_pendiente THEN 'OMITIR'
    WHEN "NOT_BREAD" = FALSE AND leido_santiago IS NULL THEN 'YA_RESTITUIDO'
    ELSE 'RESTITUIR'
END AS resultado
FROM diagnostico
ORDER BY citacion_id;

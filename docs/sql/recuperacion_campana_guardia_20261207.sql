-- PREPARADO PARA REVISION. NO EJECUTADO.
-- Alcance cerrado: cuatro pares aviso/citacion, Guardia 1880, empresa 1.
-- Revisar primero diagnostico_campana_guardia_20261207.sql.
-- Ejecutar completo en una sesion independiente, sin otra transaccion abierta.
-- RETURNING debe contener solo los avisos elegibles que necesitan restitucion.
-- Una segunda ejecucion sin cambios posteriores no modifica ninguna fila.
-- Solo se actualizan NOT_BREAD y NOT_FFECHALEIDO; no se insertan avisos.
BEGIN ISOLATION LEVEL READ COMMITTED;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '15s';

-- Mismo orden de bloqueo que el endpoint de derivacion: citacion, luego aviso.
-- Se bloquea en sentencias separadas para que el UPDATE tome una instantanea
-- posterior a cualquier derivacion que hubiera terminado mientras esperabamos.
SELECT c.id AS citacion_bloqueada
FROM "CITACION" c
WHERE c.id IN (39703, 39707, 39713, 39711)
ORDER BY c.id
FOR UPDATE OF c;

SELECT n.id AS aviso_bloqueado
FROM "NOTIFICACION" n
WHERE n.id IN (849052, 849088, 849090, 849092)
ORDER BY n.id
FOR UPDATE OF n;

WITH objetivos (aviso_id, citacion_id) AS (
    VALUES (849052, 39703), (849088, 39707),
           (849090, 39713), (849092, 39711)
)
UPDATE "NOTIFICACION" n
SET "NOT_BREAD" = FALSE, "NOT_FFECHALEIDO" = NULL
FROM objetivos o, "CITACION" c
WHERE n.id = o.aviso_id AND c.id = o.citacion_id
  AND n."NOT_BHABILITADO" = TRUE
  AND n."USER_RECEIVER_ID_id" = 1880 AND n."EP_NID_id" = 1
  AND n."NOT_CURL" = '/pla_listone/' || c."PL_NID_id"::text
                          || '?citacion=' || c.id::text
  AND (n."NOT_BREAD" IS DISTINCT FROM FALSE OR n."NOT_FFECHALEIDO" IS NOT NULL)
  AND c."EP_NID_id" = 1 AND c."CI_CTIPO" = 'DESPACHO' AND c."SC_NID_id" = 76
  AND c."CI_CESTADO" = 'EN PROCESO'
  AND c."CI_BHABILITADO" = TRUE AND c."CI_BARCHIVADO" = FALSE
  AND c."CI_FFECHATERMINO" IS NULL
  AND EXISTS (
      SELECT 1 FROM "USERS_EMPRESA" ue
      WHERE ue."US_NID_id" = 1880 AND ue."EP_NID_id" = 1
  )
  AND EXISTS (
      SELECT 1 FROM "ETAPA_LOG" el
      JOIN "DETALLE_SECUENCIA" ds
        ON ds."SC_NID_id" = el."SC_NID_id"
       AND ds."ET_NID_id" = el."ET_NID_id" AND ds."SE_BHABILITADO" = TRUE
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
  )
RETURNING n.id AS aviso_restituido, o.citacion_id,
          n."USER_RECEIVER_ID_id", n."EP_NID_id",
          n."NOT_BREAD", n."NOT_FFECHALEIDO";

COMMIT;

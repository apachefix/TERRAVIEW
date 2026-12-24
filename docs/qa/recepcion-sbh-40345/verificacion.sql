-- Solo lectura HANA QA. Ejecutar en la sociedad de prueba.

SELECT "SCHEMA_NAME","TABLE_NAME","COLUMN_NAME","DATA_TYPE_NAME","LENGTH"
FROM "SYS"."TABLE_COLUMNS"
WHERE "SCHEMA_NAME"='SBO_TST_SBH_USD' AND (("TABLE_NAME" IN ('DRF1','PDN1','ODRF','OPDN') AND "COLUMN_NAME"='U_NXTicket')
 OR ("TABLE_NAME" IN ('ODRF','OPDN') AND "COLUMN_NAME"='U_NXNombreTransporte'))
ORDER BY "TABLE_NAME";

SELECT P."DocNum",P."DocEntry",L."LineNum",L."ItemCode",L."WhsCode",L."OpenQty",P."Comments" FROM "SBO_TST_SBH_USD"."OPOR" P JOIN "SBO_TST_SBH_USD"."POR1" L ON L."DocEntry"=P."DocEntry"
WHERE P."DocEntry" IN (6866,7003) AND L."LineNum"=0;

SELECT D."DocEntry",D."DocNum", D."DocStatus", D."FolioNum",L."BaseEntry",L."BaseLine",L."WhsCode",L."U_NXTicket", L."Quantity", P."Comments" AS "OPOR", D."Comments" AS "ODRF"
FROM "SBO_TST_SBH_USD"."ODRF" D JOIN "SBO_TST_SBH_USD"."DRF1" L ON L."DocEntry"=D."DocEntry"
JOIN "SBO_TST_SBH_USD"."OPOR" P ON P."DocEntry"=L."BaseEntry"
WHERE D."ObjType"='20' AND L."BaseType"=22 AND D."DocEntry" IN (3578,3579,3580,3581)
ORDER BY D."DocEntry";

SELECT E."DocEntry",E."DocNum",E."FolioNum",E."draftKey",E."DataSource",E."CANCELED",L."BaseEntry", L."BaseLine",L."U_NXTicket",L."Quantity",L."ItemCode",L."WhsCode",P."DocNum" AS "Pedido",P."Comments" AS "OPOR",D."Comments" AS "ODRF",E."Comments" AS "OPDN"
FROM "SBO_TST_SBH_USD"."OPDN" E JOIN "SBO_TST_SBH_USD"."PDN1" L ON E."DocEntry"=L."DocEntry"
JOIN "SBO_TST_SBH_USD"."OPOR" P ON P."DocEntry"=L."BaseEntry"
LEFT JOIN "SBO_TST_SBH_USD"."ODRF" D ON D."DocEntry"=E."draftKey"
WHERE L."BaseType"=22 AND L."BaseLine"=0 AND ((L."BaseEntry"=6866 AND E."DocEntry" IN (20158,20517,20519))
 OR (L."BaseEntry"=7003 AND E."DocEntry" IN (20522,20523))) ORDER BY E."DocEntry";

SELECT 'ODRF' AS "tabla","DocEntry","U_NXRutTransporte","U_NXNombreTransporte","U_NXRutChofer","U_NXNombreChofer","U_NXTelefonoChofer","U_NXPatente","U_NXSemi" FROM "SBO_TST_SBH_USD"."ODRF" WHERE "DocEntry"=3579 UNION ALL SELECT 'OPDN' AS "tabla","DocEntry","U_NXRutTransporte","U_NXNombreTransporte","U_NXRutChofer","U_NXNombreChofer","U_NXTelefonoChofer","U_NXPatente","U_NXSemi" FROM "SBO_TST_SBH_USD"."OPDN" WHERE "DocEntry"=20519;

SELECT H."DocEntry",H."DocNum",H."FolioNum",H."draftKey",H."CANCELED",L."BaseEntry",L."BaseLine",L."WhsCode"
FROM "SBO_TST_SBH_USD"."OPDN" H JOIN "SBO_TST_SBH_USD"."PDN1" L ON L."DocEntry"=H."DocEntry"
WHERE H."draftKey" IN (3578,3579,3580,3581) OR H."FolioNum" BETWEEN 8265400 AND 8265405 ORDER BY H."DocEntry";


SELECT H."DocEntry",H."DocNum",H."FolioNum",L."BaseEntry",L."BaseLine",L."U_NXTicket",L."Quantity",L."WhsCode",H."draftKey",H."Comments",H."DataSource",H."CANCELED",L."ItemCode" FROM "SBO_TST_SBH_USD"."OPDN" H JOIN "SBO_TST_SBH_USD"."PDN1" L ON H."DocEntry"=L."DocEntry" WHERE H."FolioNum" BETWEEN 8265400 AND 8265405 AND L."BaseType"=22 ORDER BY H."FolioNum" ;

SELECT "DocEntry","DocNum","FolioNum" FROM "SBO_TST_SBH_USD"."OPDN" WHERE "FolioNum"=8265403 AND "DocEntry" IN (SELECT "DocEntry" FROM "SBO_TST_SBH_USD"."PDN1" WHERE "BaseType"=22 AND "BaseEntry"=6618 AND "BaseLine"=0);

-- Referencia manual. El cliente indica una entrada interactiva (I) sin borrador.
SELECT E."DocEntry", E."DocNum", E."FolioNum", E."DataSource", E."draftKey", L."BaseEntry", L."BaseLine",
       P."Comments" AS "Pedido", E."Comments" AS "Entrada", L."U_NXTicket"
FROM "SBO_TST_SBH_USD"."OPDN" E JOIN "SBO_TST_SBH_USD"."PDN1" L ON E."DocEntry"=L."DocEntry"
JOIN "SBO_TST_SBH_USD"."OPOR" P ON P."DocEntry"=L."BaseEntry"
WHERE L."BaseType"=22 AND L."BaseEntry"=6866 AND L."BaseLine"=0
  AND E."DocEntry"=20158 AND E."DataSource"='I' AND E."CANCELED"='N';

-- New Jersey P3. Sociedad de pruebas de empresa 2.
SELECT "SCHEMA_NAME", "TABLE_NAME", "COLUMN_NAME", "DATA_TYPE_NAME", "LENGTH"
FROM "SYS"."TABLE_COLUMNS"
WHERE "SCHEMA_NAME"='SBO_TST_SBH_USD' AND "TABLE_NAME"='WTR1' AND "COLUMN_NAME"='U_NXTicket';

-- Una transferencia, una línea, folio SAL 0004037108. Releer todas las coincidencias por citación.
SELECT H."DocEntry", H."DocNum", H."Ref2", H."CANCELED", H."Comments",
       L."LineNum", L."ItemCode", L."FromWhsCod", L."WhsCode", L."Quantity", L."U_NXTicket"
FROM "SBO_TST_SBH_USD"."OWTR" H
JOIN "SBO_TST_SBH_USD"."WTR1" L ON L."DocEntry"=H."DocEntry"
WHERE H."Ref2"='40371';

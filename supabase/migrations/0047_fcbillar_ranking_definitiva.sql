-- FCBillar cloud schema: si la mitjana d'una fila de rànquing és definitiva.
--
-- La federació marca cada fila amb «Def» (sí/no): un jugador amb mitjana
-- provisional té caràcter de rànquing provisional i, segons l'Art. XIX.10 del
-- reglament d'Opens, no té dret als premis «Millor 61-180» ni «Millor 181 al
-- final». El publicador i el directe de la web l'usen per no donar-los-hi.
-- NULL = no es sap (files publicades abans d'aquesta columna): no s'exclou ningú.
-- Ho omple cloud_sync.publish_rankings des de extras_json["definitiva"].
--
-- Les polítiques de lectura i els grants són de taula (0001), així que la columna
-- nova ja és llegible per anon/authenticated.

alter table fcbillar.ranking_entries
    add column if not exists definitiva boolean;

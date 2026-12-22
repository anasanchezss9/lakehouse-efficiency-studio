{#- Tabelas internas fora da linhagem do C07 e do C45 (o mesmo critério do C46): nome iniciado por __ (monitoramento de
    qualidade, tabelas sincronizadas, materializações), event_log_* de pipelines, schema iniciado por __
    (system.__internal_*), o catálogo system (só a Databricks escreve nele) e catálogos __databricks_internal. -#}
{% macro nao_interna(col) -%}
(element_at(split({{ col }}, '\\.'), -1) NOT LIKE '\\_\\_%' AND element_at(split({{ col }}, '\\.'), -1) NOT LIKE 'event\\_log\\_%'
     AND {{ col }} NOT LIKE '%.\\_\\_%.%' AND element_at(split({{ col }}, '\\.'), 1) <> 'system'
     AND {{ col }} NOT LIKE '\\_\\_databricks\\_internal%')
{%- endmacro %}

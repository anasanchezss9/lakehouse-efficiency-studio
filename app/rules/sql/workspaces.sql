-- Seletor de escopo (M1): workspaces da conta.
SELECT workspace_id, workspace_name, workspace_url, status
FROM {{ s.workspaces_latest }}
WHERE status IS NULL OR status NOT IN ('CANCELLED', 'DELETED')
ORDER BY workspace_name

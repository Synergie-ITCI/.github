-- Synthetic rows only, written against the pre-release schema before any migration.
-- They feed the data-dependent steps: the June users.blocked_at index, the audit row
-- for a project registered by hand, and the deactivated-to-blocked conversion.
INSERT INTO users (name, email, password, role, blocked_at, auth_provider, auth_tenant_id, auth_subject, microsoft_id, created_at, updated_at) VALUES
  ('Rehearsal Admin', 'rehearsal.admin@example.invalid', '!', 'admin', NULL, 'microsoft', '11111111-1111-4111-8111-111111111111', '00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000001', NOW(), NOW()),
  ('Rehearsal One', 'rehearsal.one@example.invalid', '!', 'user', NULL, 'microsoft', '11111111-1111-4111-8111-111111111111', '00000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000002', NOW(), NOW()),
  ('Rehearsal Blocked', 'rehearsal.blocked@example.invalid', '!', 'user', NOW(), NULL, NULL, NULL, NULL, NOW(), NOW()),
  ('Rehearsal Leaver', 'rehearsal.leaver@example.invalid', '!', 'user', NULL, NULL, NULL, NULL, NULL, NOW(), NOW());
INSERT INTO sso_projects (created_by, name, slug, project_key, project_url, login_url, sso_enabled, token_ttl_seconds, is_active, created_at, updated_at)
  SELECT id, 'Rehearsal Project', 'scholarship-ops-intelligence', 'scholarship-ops-intelligence', 'https://rehearsal.example.invalid', 'https://rehearsal.example.invalid/sso', 1, 120, 1, NOW(), NOW()
  FROM users WHERE email = 'rehearsal.admin@example.invalid';
INSERT INTO project_user (sso_project_id, user_id, created_at, updated_at)
  SELECT p.id, u.id, NOW(), NOW() FROM sso_projects p, users u
  WHERE p.project_key = 'scholarship-ops-intelligence' AND u.email LIKE 'rehearsal.%';
INSERT INTO project_assignment_audits (actor_user_id, target_user_id, sso_project_id, action, actor_name, target_name, target_email, project_name, created_at)
  SELECT u.id, u.id, p.id, 'assigned', u.name, u.name, u.email, p.name, NOW() FROM sso_projects p, users u
  WHERE p.project_key = 'scholarship-ops-intelligence' AND u.email = 'rehearsal.one@example.invalid';
INSERT INTO login_logs (user_id, provider, email, status, context, logged_at, created_at, updated_at)
  SELECT id, 'microsoft', email, 'success', '{"synthetic": true}', NOW(), NOW(), NOW() FROM users
  WHERE email = 'rehearsal.one@example.invalid';

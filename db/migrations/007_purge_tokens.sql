-- The append-only delete triggers checked @seccheck_purge, but a new connection could still delete:
-- MySQL didn't reliably see that variable as unset inside the triggers. A purge now registers its
-- connection here, inside its transaction, and the triggers allow deletes only from that connection.
CREATE TABLE purge_tokens (
  connection_id BIGINT UNSIGNED PRIMARY KEY
);

DROP TRIGGER audit_log_no_delete;
DROP TRIGGER ticket_versions_no_delete;
DROP TRIGGER ticket_version_teams_no_delete;
DROP TRIGGER ticket_claims_no_delete;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log FOR EACH ROW
  IF NOT EXISTS (SELECT 1 FROM purge_tokens WHERE connection_id = CONNECTION_ID()) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_log is append-only'; END IF;
CREATE TRIGGER ticket_versions_no_delete BEFORE DELETE ON ticket_versions FOR EACH ROW
  IF NOT EXISTS (SELECT 1 FROM purge_tokens WHERE connection_id = CONNECTION_ID()) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ticket_versions is append-only'; END IF;
CREATE TRIGGER ticket_version_teams_no_delete BEFORE DELETE ON ticket_version_teams FOR EACH ROW
  IF NOT EXISTS (SELECT 1 FROM purge_tokens WHERE connection_id = CONNECTION_ID()) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ticket_version_teams is append-only'; END IF;
CREATE TRIGGER ticket_claims_no_delete BEFORE DELETE ON ticket_claims FOR EACH ROW
  IF NOT EXISTS (SELECT 1 FROM purge_tokens WHERE connection_id = CONNECTION_ID()) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ticket_claims is append-only'; END IF;

-- 등록 정보는 소유 원장별로 분산 발행한다. 이미지와 시트의 경로 및 해시는 참조로 복원한다.
CREATE TABLE content.asset_registrations (
    management_id text NOT NULL CHECK (management_id <> ''),
    version text NOT NULL CHECK (version <> ''),
    owner_file text NOT NULL CHECK (owner_file !~ '(^/|\.\.)' AND owner_file LIKE '%.yaml'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document)='object' AND document ? 'source'),
    PRIMARY KEY (management_id,version)
);
CREATE UNIQUE INDEX asset_registration_paths ON content.asset_registrations ((document->>'path'));
GRANT SELECT ON content.asset_registrations TO asset_content_reader;
GRANT SELECT, INSERT, UPDATE, DELETE ON content.asset_registrations TO asset_content_writer;
CREATE TRIGGER record_ledger_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON content.asset_registrations
    FOR EACH STATEMENT EXECUTE FUNCTION content.record_ledger_change();

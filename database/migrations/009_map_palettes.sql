-- 항목은 불변 버전 단위로 함께 발행한다. 실행 맵 교체 중에는 FK 검사를 커밋까지 미룬다.
CREATE TABLE content.palette_versions (
    palette_id text NOT NULL CHECK (palette_id ~ '^[a-z][a-z0-9_-]*$'),
    palette_version integer NOT NULL CHECK (palette_version > 0),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'
        AND document ?& ARRAY['id','version','kind','entries']
        AND document->>'id' = palette_id AND document->'version' = to_jsonb(palette_version)
        AND document->>'kind' IN ('tile','billboard') AND jsonb_typeof(document->'entries') = 'object'
        AND document->'entries' <> '{}'::jsonb),
    PRIMARY KEY (palette_id,palette_version)
);
CREATE TABLE content.map_palette_documents (
    document_path text PRIMARY KEY REFERENCES content.map_documents(document_path) DEFERRABLE INITIALLY DEFERRED,
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'
        AND document ?& ARRAY['schemaVersion','bindings','terrainLegend','document']
        AND document->'schemaVersion' = '2'::jsonb AND jsonb_typeof(document->'bindings') = 'object')
);
GRANT SELECT ON content.palette_versions, content.map_palette_documents TO asset_content_reader;
GRANT SELECT, INSERT ON content.palette_versions TO asset_content_writer;
GRANT SELECT, INSERT, UPDATE, DELETE ON content.map_palette_documents TO asset_content_writer;
CREATE TRIGGER record_ledger_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON content.palette_versions
    FOR EACH STATEMENT EXECUTE FUNCTION content.record_ledger_change();
CREATE TRIGGER record_ledger_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON content.map_palette_documents
    FOR EACH STATEMENT EXECUTE FUNCTION content.record_ledger_change();

-- NOTIFY는 깨우기 전용이다. 연결이 끊겨도 커밋된 작업은 DB에 남는다.
CREATE TABLE content.ledger_changes (
    transaction_id xid8 NOT NULL DEFAULT pg_current_xact_id(),
    table_name text NOT NULL,
    PRIMARY KEY(transaction_id,table_name)
);
CREATE TABLE content.ledger_sync_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    base_commit text, base_hashes jsonb NOT NULL DEFAULT '{}',
    published_hash text, last_error text
);
INSERT INTO content.ledger_sync_state DEFAULT VALUES;
GRANT SELECT,INSERT,DELETE ON content.ledger_changes TO asset_content_writer;
GRANT SELECT,UPDATE ON content.ledger_sync_state TO asset_content_writer;

CREATE FUNCTION content.record_ledger_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO content.ledger_changes(table_name) VALUES(TG_TABLE_NAME) ON CONFLICT DO NOTHING;
    IF FOUND THEN
        PERFORM pg_notify('asset_ledger_changed','');
    END IF;
    RETURN NULL;
END
$$;

DO $$
DECLARE current_table_name text;
BEGIN
    FOREACH current_table_name IN ARRAY ARRAY[
        'effect_assets','asset_types','image_versions','billboard_assets','billboard_properties',
        'map_documents','map_grid_cells','map_object_records','building_properties',
        'sprite_profiles','sprite_sheet_versions','sprite_frames','sprite_clips','sprite_clip_frames',
        'sprite_markers','sprite_action_bindings'
    ] LOOP
        EXECUTE format('CREATE TRIGGER record_ledger_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON content.%I
            FOR EACH STATEMENT EXECUTE FUNCTION content.record_ledger_change()',current_table_name);
    END LOOP;
END $$;

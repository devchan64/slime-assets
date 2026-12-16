-- 전환 중에는 원래 경로와 해시를 유지한다. 검증을 마친 버전부터 구조화된 출처로 교체한다.
ALTER TABLE content.sprite_sheet_versions RENAME COLUMN source_path TO source_metadata;
ALTER TABLE content.sprite_sheet_versions ALTER COLUMN source_metadata TYPE jsonb
    USING jsonb_build_object('legacyPath',source_metadata);
ALTER TABLE content.sprite_sheet_versions ADD CHECK (jsonb_typeof(source_metadata)='object');

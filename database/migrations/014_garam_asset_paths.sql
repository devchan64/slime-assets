-- 가람의 등록 키, 이미지·애니메이션 해시와 과거 출처 기록은 유지한다.
UPDATE content.image_versions
SET source_path = replace(source_path, 'assets/characters/default/', 'assets/characters/garam/'),
    published_path = replace(published_path, 'assets/characters/default/', 'assets/characters/garam/')
WHERE source_path LIKE 'assets/characters/default/animations/%';

UPDATE content.sprite_sheet_versions
SET metadata_path = replace(metadata_path, 'assets/characters/default/', 'assets/characters/garam/')
WHERE metadata_path LIKE 'assets/characters/default/animations/%';

UPDATE content.asset_registrations
SET document = jsonb_set(document, '{source,path}', to_jsonb(
    replace(replace(document #>> '{source,path}', 'baseline/player/default/', 'baseline/player/garam/'),
            '/default-', '/garam-')))
WHERE owner_file = 'actors/player-garam.yaml'
  AND document #>> '{source,path}' LIKE 'baseline/player/default/%';

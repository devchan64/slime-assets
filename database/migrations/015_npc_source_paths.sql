-- 등록 ID와 파일명은 그대로 두고 워크플로우 제작 원본의 디렉터리만 이전한다.
CREATE TEMP TABLE npc_source_paths (character_id text PRIMARY KEY, directory text NOT NULL) ON COMMIT DROP;
INSERT INTO npc_source_paths VALUES
    ('barden', 'npc-regional/barden'),
    ('damho', 'npc-regional/tobin'),
    ('dami', 'npc-minor/dami'),
    ('daon', 'npc-regional/daon'),
    ('doyun', 'npc-key-figures/kyle'),
    ('dren', 'npc-regional/dren'),
    ('eden', 'npc-minor/eden'),
    ('edran', 'npc-key-figures/edran'),
    ('eungyeol', 'npc-regional/kieran'),
    ('goram', 'npc-regional/volker'),
    ('guild-novice', 'npc-roles/guild-novice'),
    ('haje', 'npc-regional/haje'),
    ('harin', 'npc-regional/rine'),
    ('irek', 'npc-regional/irek'),
    ('isol', 'npc-regional/isol'),
    ('jiseo', 'npc-regional/vera'),
    ('jiwan', 'npc-regional/julian'),
    ('mael', 'npc-regional/mael'),
    ('mire', 'npc-companions/mire'),
    ('mora', 'npc-regional/mora'),
    ('mugyeom', 'npc-regional/bruno'),
    ('narin', 'npc-regional/narin'),
    ('orsen', 'npc-key-figures/orsen'),
    ('prisoner', 'npc-roles/prisoner'),
    ('raon', 'npc-companions/raon'),
    ('roen', 'npc-regional/roen'),
    ('romi', 'npc-regional/romi'),
    ('sabel', 'npc-key-figures/sabel'),
    ('seon', 'npc-companions/seon'),
    ('seorin', 'npc-regional/seorin'),
    ('serk', 'npc-key-figures/serk'),
    ('siru', 'npc-regional/siru'),
    ('suan', 'npc-regional/nika'),
    ('tesa', 'npc-companions/tesa'),
    ('yeonsu', 'npc-regional/saetbyeol'),
    ('yuna', 'npc-key-figures/yuna');

-- 이전 등록 기록도 시트 출처의 일부다. 원장 직렬화 규칙으로 확인한 출처만 이전한다.
-- 이미지와 애니메이션 해시, 시트 버전은 변경하지 않는다.
CREATE TEMP TABLE npc_source_digests (old_hash text PRIMARY KEY, new_hash text NOT NULL) ON COMMIT DROP;
INSERT INTO npc_source_digests VALUES
    ('0535edcb301221fde389127e4b080d286466ed4bf6928917056833f1dd0229da',
     '04bf1cf2187157079de36210612d3043bcdee66fdd39f386bd4c24de021d67b2'),
    ('06324f9a292f6f115e82964990a64c12cb4432fa725e85cc2feac6b6f40ac1dd',
     'c6c6916f7461740b623a4c32eeb1ddbe7b12d597635df187d2465990c4d694ee'),
    ('0dd3ee7a64c5fbb71d5cef37db29a9c9fa6f69bd9071ed20fb26f5ab8d0526a2',
     'bfe8b297f6bf0e59aae25d6419de16e90cdf61764f44c3801ff6bd40b498bc88'),
    ('2fbfe7d406e27485a6a1426edc7d94a8e102eacd2102bde178a8df0d2bc3758d',
     'df953b971aba1afdbee4e83ed17f5500d5ce082ec62f25d29ceae3084d460c29'),
    ('3348eb3e4a120093a09ed7dc61cf0e7568de4a5be559b974bd277fbeac9f151d',
     '4130ad82c975dcf098d54acdc1820c995df3dc45230680fb5457499503aaabee'),
    ('3680586d1e98e9f059892a5bb81c3327a73dc26e3cca1c3ee9f986082d58562f',
     'b7ac0c0a32bdfcd742fe303c358458759ed69ed90c02a6737a9f6743bcf0da3f'),
    ('4d3c87e1011a05af02a3327ee1fba1f952b1301ee5b6b5c8ed66df765a5dd5ba',
     'a2ae2dc6d0929135085c688e1d33126f07fb2051433585c5b1072b996272ab3c'),
    ('5cc5724abb9e81b0eb943358080879634725221feeb9065292403f020b1b9c15',
     'faba15e297f5752488161f871cafba2cfc26faf29d659d44fcc0a2e0a124e8e7'),
    ('904934934f82383a89693b8d6f20bb8482b3eb0e670f284f1d3db73775d91943',
     '1819091ae9cc2341e48e2c5cfab08b8f452dbfb5bf5462d4d9002fe9eea3cc8c'),
    ('af2753b9e155a804417714c878312978a8df607b5f952e60e584ff7745951a39',
     '56f1bae0950fbaacdcb24105c0c613648924c00a8de4cbf4e184432aa02a9371'),
    ('b02e34c516406a455216f3ffb909f88443f87ce34d14fe29c8bee5d8538fec73',
     'fa087378883d31dc940095e0a253b30bb2f3c463f368ad23c3bd43c9d0b887ec'),
    ('c33a2b48dce7c31c28aa572a968771007dda41246ea925432ae9b6016dba4c02',
     '46d18e0bbbcb8f5bccff34471c6f2008018a8492747adc1898538399d095dbd7'),
    ('c7f9cd5dd4ca322ff0af11ab81685d0945be698f76e5a9dcf0d0610621f47465',
     'f914bd61c250fdf41d8d6dfd3b63136f58ee97d33457ff7ec56bfe396b1f937f'),
    ('cdab699df555c076b8e078d2b5286454a6eb53e6c26946c0401fa564835aca6d',
     '73dd157865d2082062b2fb996df6ada3265b6aa3ec134a76805104cac494e73f'),
    ('eb016e92831ae90332e4eec5fdc8c5c317bc31c4e303f0da388bb019aa216b65',
     '67dfdaddcdb067861f00e028383931265bda216b9088e022253a5db8af7742ef');

CREATE FUNCTION pg_temp.npc_source_path(old_path text) RETURNS text
LANGUAGE sql STABLE STRICT AS $$
    SELECT 'baseline/' || directory || '/' || split_part(old_path, '/', 4)
    FROM npc_source_paths
    WHERE character_id = split_part(old_path, '/', 3)
      AND old_path ~ '^baseline/npc/[^/]+/[^/]+$'
$$;

UPDATE content.asset_registrations
SET document = jsonb_set(document, '{source,path}', to_jsonb(pg_temp.npc_source_path(document #>> '{source,path}')))
WHERE document #>> '{source,repository}' = 'slime-workflow'
  AND pg_temp.npc_source_path(document #>> '{source,path}') IS NOT NULL;

UPDATE content.asset_registrations
SET document = jsonb_set(document, '{source,artifact}', to_jsonb(pg_temp.npc_source_path(document #>> '{source,artifact}')))
WHERE document #>> '{source,repository}' = 'slime-workflow'
  AND pg_temp.npc_source_path(document #>> '{source,artifact}') IS NOT NULL;

UPDATE content.sprite_sheet_versions AS sheet
SET source_metadata = jsonb_set(sheet.source_metadata, '{previousRegistrations}', (
        SELECT jsonb_agg(
            CASE WHEN pg_temp.npc_source_path(entry #>> '{source,path}') IS NULL THEN entry
                 ELSE jsonb_set(entry, '{source,path}', to_jsonb(pg_temp.npc_source_path(entry #>> '{source,path}')))
            END ORDER BY position
        )
        FROM jsonb_array_elements(sheet.source_metadata->'previousRegistrations') WITH ORDINALITY AS prior(entry, position)
    )),
    source_sha256 = digest.new_hash
FROM npc_source_digests AS digest
WHERE sheet.source_sha256 = digest.old_hash;

DROP FUNCTION pg_temp.npc_source_path(text);

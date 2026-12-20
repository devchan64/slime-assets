-- 인물 신장은 동작과 분리한다. NULL은 기존 몬스터 체급이나 기본 신장을 유지한다.
ALTER TABLE content.sprite_profiles
    ADD COLUMN height_percent integer,
    ADD CONSTRAINT positive_height_percent CHECK (height_percent > 0);
UPDATE content.sprite_profiles SET height_percent = 100 WHERE actor_kind = 'player' AND profile_id = 'default';
ALTER TABLE content.sprite_profiles ADD CONSTRAINT fixed_player_height
    CHECK (actor_kind <> 'player' OR profile_id <> 'default' OR height_percent IS NOT DISTINCT FROM 100);

-- 동료만 필드 배우 ID의 길이 제한을 적용한다. 기존 문자 제약은 005에서 유지한다.
ALTER TABLE content.sprite_profiles
    ADD CONSTRAINT companion_profile_id_length CHECK (actor_kind <> 'companion' OR length(profile_id) <= 64);

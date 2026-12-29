-- 미지정 행은 기존 둥근 모서리 투영을 유지한다.
ALTER TABLE content.billboard_properties
    ADD COLUMN shadow_shape text CHECK (shadow_shape IN ('circle', 'rectangle'));

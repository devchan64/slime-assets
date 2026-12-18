ALTER TABLE content.billboard_properties
    ADD COLUMN shadow_gradient_start numeric NOT NULL DEFAULT 0.55 CHECK (shadow_gradient_start BETWEEN 0 AND 1.5),
    ADD COLUMN shadow_length_ratio numeric NOT NULL DEFAULT 0.45 CHECK (shadow_length_ratio BETWEEN 0 AND 1),
    ADD COLUMN shadow_opacity numeric NOT NULL DEFAULT 0.40 CHECK (shadow_opacity BETWEEN 0 AND 1);

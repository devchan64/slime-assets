ALTER TABLE content.sprite_profiles DROP CONSTRAINT fixed_player_height,
    ADD CONSTRAINT fixed_player_height CHECK (
        actor_kind <> 'player' OR profile_id NOT IN ('default','garam') OR height_percent IS NOT DISTINCT FROM 100
    );

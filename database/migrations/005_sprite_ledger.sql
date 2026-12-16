-- 시트 버전은 프레임·클립의 공통 식별자다. 재생 순서와 원본 프레임 순서는 다를 수 있다.
CREATE TABLE content.sprite_profiles (
    profile_id text PRIMARY KEY CHECK (profile_id ~ '^[a-z][a-z0-9_-]*$'),
    actor_kind text NOT NULL CHECK (actor_kind IN ('player','companion','monster')),
    display_name text NOT NULL CHECK (display_name <> ''),
    artwork_direction text NOT NULL CHECK (artwork_direction IN ('down_left','down_right')),
    retired boolean NOT NULL DEFAULT false
);
CREATE TABLE content.sprite_sheet_versions (
    animation_id text NOT NULL, sheet_version text NOT NULL,
    image_id text NOT NULL, image_version text NOT NULL,
    metadata_path text NOT NULL, source_path text NOT NULL,
    metadata_sha256 text NOT NULL CHECK (metadata_sha256 ~ '^[0-9a-f]{64}$'),
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    fps integer CHECK (fps BETWEEN 1 AND 1000),
    has_markers boolean NOT NULL,
    PRIMARY KEY (animation_id,sheet_version),
    FOREIGN KEY (image_id,image_version) REFERENCES content.image_versions
);
CREATE TABLE content.sprite_frames (
    animation_id text NOT NULL, sheet_version text NOT NULL, frame_id text NOT NULL,
    frame_order integer NOT NULL CHECK (frame_order>=0),
    rect_x integer NOT NULL CHECK (rect_x>=0), rect_y integer NOT NULL CHECK (rect_y>=0),
    width integer NOT NULL CHECK (width>0), height integer NOT NULL CHECK (height>0),
    anchor_x numeric NOT NULL, anchor_y numeric NOT NULL,
    PRIMARY KEY (animation_id,sheet_version,frame_id),
    UNIQUE(animation_id,sheet_version,frame_order),
    FOREIGN KEY (animation_id,sheet_version) REFERENCES content.sprite_sheet_versions
);
CREATE TABLE content.sprite_clips (
    animation_id text NOT NULL, sheet_version text NOT NULL, clip_id text NOT NULL,
    clip_order integer NOT NULL CHECK (clip_order>=0), action text NOT NULL,
    direction text NOT NULL CHECK(direction IN ('down_left','down_right','up_left','up_right')),
    loop boolean NOT NULL, next_clip_id text CHECK (NOT loop OR next_clip_id IS NULL),
    PRIMARY KEY (animation_id,sheet_version,clip_id),
    UNIQUE(animation_id,sheet_version,clip_order),
    UNIQUE(animation_id,sheet_version,action,direction),
    FOREIGN KEY (animation_id,sheet_version) REFERENCES content.sprite_sheet_versions,
    FOREIGN KEY (animation_id,sheet_version,next_clip_id) REFERENCES content.sprite_clips DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE content.sprite_clip_frames (
    animation_id text NOT NULL, sheet_version text NOT NULL, clip_id text NOT NULL,
    frame_index integer NOT NULL CHECK (frame_index>=0), frame_id text NOT NULL,
    duration_ms integer NOT NULL CHECK(duration_ms>0),
    PRIMARY KEY (animation_id,sheet_version,clip_id,frame_index),
    FOREIGN KEY (animation_id,sheet_version,clip_id) REFERENCES content.sprite_clips,
    FOREIGN KEY (animation_id,sheet_version,frame_id) REFERENCES content.sprite_frames
);
CREATE TABLE content.sprite_markers (
    animation_id text NOT NULL, sheet_version text NOT NULL, clip_id text NOT NULL,
    frame_index integer NOT NULL, marker_type text NOT NULL CHECK(marker_type IN ('hit','hurtStart')),
    marker_order integer NOT NULL CHECK(marker_order>=0),
    PRIMARY KEY (animation_id,sheet_version,clip_id,frame_index,marker_type),
    UNIQUE(animation_id,sheet_version,marker_order),
    FOREIGN KEY (animation_id,sheet_version,clip_id,frame_index) REFERENCES content.sprite_clip_frames
);
CREATE TABLE content.sprite_action_bindings (
    profile_id text NOT NULL REFERENCES content.sprite_profiles,
    context text NOT NULL CHECK(context IN ('field','battle','story')),
    action text NOT NULL, animation_id text NOT NULL, sheet_version text NOT NULL, clip_id text NOT NULL,
    playback_fps integer CHECK(playback_fps BETWEEN 1 AND 1000),
    body_height numeric CHECK(body_height>0), scale_ratio numeric NOT NULL DEFAULT 1 CHECK(scale_ratio>0),
    fixed_frame_index integer,
    PRIMARY KEY(profile_id,context,action),
    FOREIGN KEY (animation_id,sheet_version,clip_id) REFERENCES content.sprite_clips,
    FOREIGN KEY (animation_id,sheet_version,clip_id,fixed_frame_index) REFERENCES content.sprite_clip_frames
);
GRANT SELECT ON content.sprite_profiles,content.sprite_sheet_versions,content.sprite_frames,
    content.sprite_clips,content.sprite_clip_frames,content.sprite_markers,content.sprite_action_bindings
    TO asset_content_reader,asset_content_writer;
GRANT INSERT ON content.sprite_sheet_versions,content.sprite_frames,content.sprite_clips,
    content.sprite_clip_frames,content.sprite_markers TO asset_content_writer;
GRANT INSERT,UPDATE,DELETE ON content.sprite_profiles,content.sprite_action_bindings TO asset_content_writer;

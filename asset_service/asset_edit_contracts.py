"""에셋 편집 응답과 원장 등록이 공유하는 식별자다."""
MAP_DOCUMENTS_TABLE = 'map_documents'
WARD_TOWER_KIND = 'ward-tower'
MANAGEMENT_GATEWAY_EDITOR = 'management-gateway'
PENDING_SNAPSHOT_STATE = 'pending'
REGISTERED_ASSET_PREFIX = '/registered-assets/'
BILLBOARD_VERSION_PREFIX = 'source-sha256-'
BILLBOARD_VERSION_DIRECTORY = 'assets/billboards/versions/'


def billboard_image_path(image_sha256_digest):
    return f'{BILLBOARD_VERSION_DIRECTORY}{image_sha256_digest}.png'

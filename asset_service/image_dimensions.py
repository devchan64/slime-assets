"""원본 전체를 디코딩하지 않고 PNG와 WebP 헤더에서 표시 크기를 읽는다."""
from struct import unpack_from

PNG_FILE_EXTENSION = '.png'
WEBP_FILE_EXTENSION = '.webp'
PNG_HEADER_PREFIX = b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR'
WEBP_RIFF_SIGNATURE = b'RIFF'
WEBP_FILE_SIGNATURE = b'WEBP'
WEBP_LOSSY_CHUNK = b'VP8 '
WEBP_LOSSLESS_CHUNK = b'VP8L'
WEBP_EXTENDED_CHUNK = b'VP8X'
WEBP_KEYFRAME_SIGNATURE = b'\x9d\x01\x2a'
WEBP_DIMENSION_MASK = 0x3fff
IMAGE_HEADER_LENGTH = 30


def read_webp_dimensions(image_header_bytes):
    if (image_header_bytes[:4] != WEBP_RIFF_SIGNATURE or image_header_bytes[8:12] != WEBP_FILE_SIGNATURE
            or len(image_header_bytes) < 25):
        return None
    first_chunk_type = image_header_bytes[12:16]
    if first_chunk_type == WEBP_LOSSLESS_CHUNK and image_header_bytes[20] == 0x2f:
        # VP8L은 폭과 높이에서 1을 뺀 값을 각각 14비트로 이어 저장한다.
        packed_image_size = unpack_from('<I', image_header_bytes, 21)[0]
        return (packed_image_size & WEBP_DIMENSION_MASK) + 1, ((packed_image_size >> 14) & WEBP_DIMENSION_MASK) + 1
    if len(image_header_bytes) < IMAGE_HEADER_LENGTH:
        return None
    if first_chunk_type == WEBP_EXTENDED_CHUNK:
        # 애니메이션도 개별 프레임 대신 전체 캔버스 크기로 등록한다.
        return int.from_bytes(image_header_bytes[24:27], 'little') + 1, int.from_bytes(image_header_bytes[27:30], 'little') + 1
    if first_chunk_type == WEBP_LOSSY_CHUNK and image_header_bytes[23:26] == WEBP_KEYFRAME_SIGNATURE:
        encoded_image_width, encoded_image_height = unpack_from('<HH', image_header_bytes, 26)
        return encoded_image_width & WEBP_DIMENSION_MASK, encoded_image_height & WEBP_DIMENSION_MASK
    return None


def verify_image_dimensions(source_file_stream, registered_asset_entry):
    if 'width' not in registered_asset_entry:
        return
    source_image_path = registered_asset_entry['path']
    normalized_image_path = source_image_path.lower()
    if not normalized_image_path.endswith((PNG_FILE_EXTENSION, WEBP_FILE_EXTENSION)):
        return
    image_header_bytes = source_file_stream.read(IMAGE_HEADER_LENGTH)
    source_file_stream.seek(0)
    if normalized_image_path.endswith(WEBP_FILE_EXTENSION):
        actual_image_size = read_webp_dimensions(image_header_bytes)
    elif image_header_bytes.startswith(PNG_HEADER_PREFIX) and len(image_header_bytes) >= 24:
        actual_image_size = unpack_from('>II', image_header_bytes, 16)
    else:
        actual_image_size = None
    if actual_image_size is None:
        raise ValueError('등록 이미지 헤더 오류 ' + source_image_path)
    registered_image_size = registered_asset_entry['width'], registered_asset_entry['height']
    if actual_image_size != registered_image_size:
        raise ValueError(f'등록 이미지 규격 불일치 {source_image_path} 등록 {registered_image_size} 실제 {actual_image_size}')

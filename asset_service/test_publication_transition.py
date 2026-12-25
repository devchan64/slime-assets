"""발행 복구는 DB 기준과 디스크 세대가 모두 기록에 맞을 때만 허용한다."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asset_service.ledger_publisher import matches_publication_transition, record_publication_transition
from asset_service.local_asset_paths import PUBLICATION_TRANSITION_FILE


class PublicationTransitionTests(TestCase):
    def test_first_publication_retry_accepts_only_recorded_generations(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / PUBLICATION_TRANSITION_FILE
            before, after, unrelated = 'a' * 64, 'b' * 64, 'c' * 64
            self.assertFalse(matches_publication_transition(marker, None, before))
            record_publication_transition(root, root, None, before, None)
            self.assertTrue(matches_publication_transition(marker, None, before))
            self.assertFalse(matches_publication_transition(marker, before, None))
            record_publication_transition(root, root, before, after, {'published_hash': None})
            self.assertTrue(matches_publication_transition(marker, None, before))
            self.assertTrue(matches_publication_transition(marker, None, after))
            self.assertFalse(matches_publication_transition(marker, None, unrelated))
            self.assertFalse(matches_publication_transition(marker, unrelated, after))
            self.assertFalse(matches_publication_transition(marker, None, None))

"""원장 입력의 추적·경로·YAML 보호 경계 검증."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml
from asset_service.animation_projection import IMAGE_EDIT_SEPARATOR
from asset_service.ledger_source import AssetLedgerSource, LedgerUniqueLoader


GARAM_ANIMATION_ROOT = 'assets/characters/garam/animations/'
ORIGINAL_PLAYER_ROOT = 'assets/characters/default/animations/'


def original_registration_path(path):
    """가람으로 경로를 옮기기 전에 기록한 등록 이력은 default 경로를 유지한다."""
    if path.startswith(GARAM_ANIMATION_ROOT):
        return ORIGINAL_PLAYER_ROOT + path.removeprefix(GARAM_ANIMATION_ROOT)
    return path


class LedgerSourceBoundaryTests(unittest.TestCase):
    def test_duplicate_and_nonstring_keys_rejected(current_test_case):
        for current_document_text in ('name: first\nname: second\n', '1: value\n', 'root:\n  name: first\n  name: second\n'):
            with current_test_case.assertRaises(ValueError):
                yaml.load(current_document_text, Loader=LedgerUniqueLoader)

    def test_invalid_yaml_reports_document_path(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(['git', 'init', '-q', directory], check=True)
            source = AssetLedgerSource(directory)
            for raw in (b'items: [', b'id: one\nid: two', b'1: value'):
                with self.subTest(raw=raw), patch.object(source, 'read_ledger_bytes', return_value=raw):
                    with self.assertRaisesRegex(ValueError, 'broken.yaml'):
                        source.read_ledger_document('broken.yaml')

    def test_untracked_missing_and_symlink_rejected(current_test_case):
        with tempfile.TemporaryDirectory() as current_directory_name:
            current_repository_root = Path(current_directory_name)
            subprocess.run(['git', 'init', '-q', current_directory_name], check=True)
            current_source_path = current_repository_root / 'ledger.yaml'
            current_source_path.write_text('name: tracked\n')
            with current_test_case.assertRaisesRegex(ValueError, 'Git 추적'):
                AssetLedgerSource(current_repository_root).read_ledger_document('ledger.yaml')
            subprocess.run(['git', '-C', current_directory_name, 'add', 'ledger.yaml'], check=True)
            current_ledger_source = AssetLedgerSource(current_repository_root)
            current_test_case.assertEqual(current_ledger_source.read_ledger_document('ledger.yaml'), {'name': 'tracked'})
            current_source_path.unlink()
            with current_test_case.assertRaises(FileNotFoundError):
                current_ledger_source.read_ledger_document('ledger.yaml')
            current_external_path = current_repository_root / 'outside.yaml'
            current_external_path.write_text('name: outside\n')
            current_source_path.symlink_to(current_external_path)
            with current_test_case.assertRaisesRegex(ValueError, '일반 파일'):
                current_ledger_source.read_ledger_document('ledger.yaml')


class RepositoryLedgerTests(unittest.TestCase):
    def test_repository_ledger_hashes_and_sources(self):
        """DB 연결 없이 작업 트리의 원장 파일·테이블·등록부를 함께 검증한다."""
        from asset_service.ledger_publisher import ledger_file_hashes, verify_ledger_tree
        from asset_service.registrations import read_catalog
        from asset_service.table_ledger import load_actor_tables, read_ledger_manifest

        current_repository_root = Path(__file__).resolve().parents[1]
        current_ledger_root = current_repository_root / 'ledger'
        current_table_descriptors = read_ledger_manifest(current_ledger_root)
        verify_ledger_tree(current_ledger_root, ledger_file_hashes(current_table_descriptors))
        load_actor_tables(current_ledger_root, current_table_descriptors)
        read_catalog(current_repository_root)

    def test_city_guard_centers_preserve_both_shared_catalog_versions(self):
        from hashlib import sha256
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        assets = {row['path']: row for row in read_catalog(root)['assets']}
        path = 'assets/ui/guard-centers.yaml'
        active = assets[path]
        self.assertEqual(active['version'], 'v3')
        self.assertNotEqual(active['source'].get('lifecycle_status'), 'retired')
        history = {row['version']: row for row in assets.values()
                   if row['managementId'] == active['managementId'] and row['path'] != path}
        self.assertEqual(set(history), {'v1', 'v2'})
        for row in history.values():
            self.assertEqual(row['source']['lifecycle_status'], 'retired')
            self.assertEqual(row['source']['original_path'], path)
        self.assertNotEqual(active['source']['previous_sha256'], active['sha256'])
        catalog = yaml.safe_load((root / path).read_text())
        index = yaml.safe_load((root / 'assets/maps/city_layouts/index.yaml').read_text())
        self.assertEqual(set(catalog['cities']), set(index['data']['includes']['layouts']))
        self.assertEqual(set(catalog['cities'].values()), set(catalog['styles']))
        images = []
        shared = {'red-tile', 'teal', 'wood'}
        for city, style in catalog['cities'].items():
            if style in shared:
                shared_path = catalog['styles'][style]['path']
                self.assertTrue((root / shared_path).is_file())
                continue
            self.assertEqual(city, style)
            image = assets[catalog['styles'][style]['path']]
            self.assertEqual((image['width'], image['height']), (256, 256))
            images.append(image)
        self.assertEqual(len({row['sha256'] for row in images}), len(images))
        for row in (active, *history.values(), *images):
            self.assertEqual(sha256((root / row['path']).read_bytes()).hexdigest(), row['sha256'])

    def test_confirmed_assets_keep_previous_registration_and_recoverable_bytes(self):
        from hashlib import sha256
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        assets = {entry['path']: entry for entry in read_catalog(root)['assets']}
        previous_versions = {
            'assets/ui/fonts/pretendard-variable-1.3.9.woff2': '1.3.9',
            'assets/ui/web-public/licenses/fonts/pretendard.txt': '1.3.9',
            'assets/ui/fonts/noto-serif-kr-korean-600-5.3.2.woff': '5.3.2',
            'assets/ui/web-public/licenses/fonts/noto-serif-kr.txt': '5.3.2',
            'assets/ui/animation-labels.yaml': '30.pursuer-attack',
            'assets/ui/web-public/favicon.ico': 'v2',
            'assets/tiles/terrain/blocked/cliff-rock-face-v1.png': 'v3-user-edit-20261019',
            'assets/buildings/ward-tower-v1.png': '4ff4bd45163ad19c06169603757b108aa25a5302',
            'assets/tiles/terrain/blocked/ramp-earth-stone-wall-v1.png': 'v1-128-restored',
            'assets/tiles/terrain/road/granite-slab-road-v1.png': '2026-10-09_21-12-50-524f3c16-128',
            'assets/tiles/terrain/road/marble-circular-road-v1.png': 'v1-128-restored',
            'assets/tiles/terrain/road/ochre-pebble-road-v1.png': 'v2-128-restored',
        }
        previous_versions.update({
            'assets/sprites/effects/rest/rest-recovery-v1-source.png': 'source-v1',
            'assets/sprites/effects/safe-barrier/safe-barrier-aura-v1-source.png': 'source-v1',
        })
        for terrain_effect_name in ('firefly-swarm', 'moth-swarm', 'glow-core-cyan', 'glow-halo-lime',
                                    'glow-mushroom-cluster', 'glow-mushroom-group', 'glow-mushroom-single',
                                    'glow-spore-amber'):
            previous_versions[f'assets/sprites/effects/terrain/{terrain_effect_name}-sheet-v1.png'] = 'source-v1'
        for actor in ('daon', 'doyun', 'mire', 'mugyeom', 'seorin', 'serk', 'yuna'):
            previous_versions[f'assets/story/portraits/{actor}-face-v1.webp'] = 'v2'
        for path, version in previous_versions.items():
            with self.subTest(path=path):
                active = assets[path]
                self.assertEqual(active['version'], 'v1')
                self.assertNotEqual(active['source'].get('lifecycle_status'), 'retired')
                history = [row for row in assets.values()
                           if row['managementId'] == active['managementId'] and row['version'] == version]
                self.assertEqual(len(history), 1)
                archived = history[0]
                self.assertEqual(archived['source']['lifecycle_status'], 'retired')
                self.assertEqual(archived['source']['original_path'], path)
                self.assertNotEqual(archived['path'], path)
                if active['managementId'].startswith('ui.font.'):
                    self.assertEqual(active['source']['upstream_version'], version)
                    self.assertEqual(active['source']['artifact'], Path(path).name)
                    self.assertEqual(active['source']['repository'], archived['source']['repository'])
                    self.assertEqual(active['license'], 'OFL-1.1')
                    self.assertEqual(archived['license'], active['license'])
                    self.assertEqual(archived['sha256'], active['sha256'])
                if version == 'source-v1':
                    self.assertEqual(active['sha256'], archived['sha256'])
                    self.assertEqual((active['width'], active['height']), (archived['width'], archived['height']))
                    self.assertTrue(active['source'].items() <= archived['source'].items())
                for row in (active, archived):
                    self.assertEqual(sha256((root / row['path']).read_bytes()).hexdigest(), row['sha256'])

    def test_saltford_drying_bed_preserves_original_and_active_placement(self):
        from hashlib import sha256
        from asset_service.registrations import read_catalog

        asset_repository_root = Path(__file__).resolve().parents[1]
        drying_bed_key = 'town-saltford-shallow-drying-bed-v1'
        drying_bed_records = [entry for entry in read_catalog(asset_repository_root)['assets']
                              if entry['managementId'] == 'image.scenery.' + drying_bed_key]
        confirmed_bed_record, = [entry for entry in drying_bed_records
                                 if entry['source'].get('lifecycle_status') != 'retired']
        original_bed_record, = [entry for entry in drying_bed_records
                                if entry['path'] == f'assets/billboards/{drying_bed_key}.png']
        self.assertEqual(original_bed_record['source']['lifecycle_status'], 'retired')
        self.assertEqual(original_bed_record['version'], 'archive-sha256-' + original_bed_record['sha256'])
        self.assertEqual(confirmed_bed_record['version'], 'v1')
        self.assertNotEqual(confirmed_bed_record['sha256'], original_bed_record['sha256'])
        for current_bed_record in (original_bed_record, confirmed_bed_record):
            self.assertEqual(sha256((asset_repository_root / current_bed_record['path']).read_bytes()).hexdigest(),
                             current_bed_record['sha256'])
        prop_catalog_data = yaml.safe_load((asset_repository_root / 'assets/billboards/catalogs/props.yaml').read_bytes())
        drying_bed_prop, = [entry for entry in prop_catalog_data['billboards'] if entry['texture_key'] == drying_bed_key]
        self.assertEqual(drying_bed_prop['source_file']['path'], confirmed_bed_record['path'])
        self.assertEqual(drying_bed_prop['source_file']['sha256'], confirmed_bed_record['sha256'])
        saltford_city_data = yaml.safe_load((asset_repository_root / 'assets/maps/city_layouts/saltford.yaml').read_bytes())
        self.assertEqual(sum(entry.get('textureKey') == drying_bed_key for entry in saltford_city_data['data']['objects']), 6)

    def test_edited_sheet_v1_preserves_images_clips_markers_and_placement(self):
        import json
        from asset_service.animation_projection import project_ledger
        from asset_service.registrations import read_catalog
        from asset_service.table_ledger import load_actor_tables, read_ledger_manifest

        root = Path(__file__).resolve().parents[1]
        ledger = root / 'ledger'
        assets = {entry['path']: entry for entry in read_catalog(root)['assets']}
        tables = load_actor_tables(ledger, read_ledger_manifest(ledger))
        projections = project_ledger(ledger)
        sheets = {(row[4], row[6]): row for row in tables['sprite_sheet_versions'].values()}
        companions = ('barden daon doyun edran eungyeol goram haje harin injured-traveler irek '
                      'isol jiseo mire mora narin prisoner roen seon tesa yeonsu yuna').split()
        prefixes = {f'assets/characters/{name}/animations/{action}/{action}-v1'
                    for action, names in [('idle', companions + ['dami', 'raon', 'sabel']),
                                          ('walk', companions), ('ready', ['doyun', 'mire', 'raon']),
                                          ('attack', ['doyun', 'mire', 'raon'])] for name in names}
        for path in ('boxing/boxing-v1', 'idle/idle-26frames-v1', 'longsword-ready/ready-v1',
                     'longsword-slash/slash-v1', 'rest/rest-32frames-v1', 'walk/walk-v1'):
            prefixes.add('assets/characters/garam/animations/light-leather/' + path)
        common = ('beast crystal-bat ember-hedgehog field-rabbit giant mist-frog moss-turtle '
                  'reed-crawler ridge-boar sand-scorpion slime stone-crab').split()
        for action, names in [('hurt', common + ['lantern-moth']),
                              ('ready', common + ['captain', 'guard', 'pursuer']),
                              ('attack', ['captain', 'guard', 'lantern-moth', 'pursuer']),
                              ('walk', ['captain', 'pursuer', 'serk']),
                              ('idle', ['field-rabbit', 'pursuer', 'serk'])]:
            prefixes.update(f'assets/sprites/monsters/registered/{name}/{action}-v1/sheet' for name in names)
        self.assertEqual(len(prefixes), 95)
        for prefix in sorted(prefixes):
            png, meta = prefix + '.png', prefix + '.animation.json'
            with self.subTest(path=meta):
                original_meta = original_registration_path(meta)
                sheet, = (
                    row for row in tables['sprite_sheet_versions'].values()
                    if row[4] == meta and 'sheetHistoryId' in row[5]
                    and any(entry['path'] == original_meta and IMAGE_EDIT_SEPARATOR in entry['version']
                            for entry in row[5].get('previousRegistrations', []))
                )
                source, digest = sheet[5:7]
                registrations = {entry['path']: entry for entry in source['previousRegistrations']}
                previous = {path: registrations[original_registration_path(path)] for path in (png, meta)}
                image = tables['image_versions'][tuple(sheet[2:4])]
                old_hash = previous[meta]['sha256']
                old = sheets[meta, old_hash]
                self.assertEqual(previous[png]['version'], previous[meta]['version'])
                for path in (png, meta):
                    self.assertEqual(assets[path]['version'], 'v1')
                    self.assertEqual(assets[path]['managementId'], previous[path]['managementId'])
                old_image = tables['image_versions'][tuple(old[2:4])]
                self.assertEqual(old_image[2:4], [png, previous[png]['sha256']])
                self.assertEqual(image[2:], old_image[2:])
                for key, value in old[5].items():
                    if key != 'previousRegistrations':
                        self.assertEqual(source[key], value)
                original = json.loads(projections[meta][old_hash])
                confirmed = json.loads(projections[meta][digest])
                self.assertEqual(confirmed, dict(original, version='v1', historyId=source['sheetHistoryId']))

    def test_monster_idle_v1_preserves_original_sheet_and_registration_pair(self):
        import json
        from hashlib import sha256
        from asset_service.animation_projection import project_ledger
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        assets = {entry['path']: entry for entry in read_catalog(root)['assets']}
        projections = project_ledger(root / 'ledger')
        species = ('ash-fox', 'beast', 'crystal-bat', 'crystal-lizard', 'ember-hedgehog',
                   'giant', 'lantern-moth', 'mist-frog', 'moss-turtle', 'reed-crawler',
                   'ridge-boar', 'sand-scorpion', 'slime', 'stone-crab')
        cases = [(name, f'registered/{name}/idle-v1/sheet', 'v1', 'v1-placement-v1')
                 for name in species]
        for name in ('crystal-bat', 'ember-hedgehog', 'mist-frog', 'moss-turtle', 'sand-scorpion'):
            cases.append((name, f'standing-v1/down-left-v1/{name}-idle-v1', 'v1', 'v1-6fps'))
        legacy = {'field-rabbit': 'rabbit-idle', 'lantern-moth': 'lantern-moth-idle'}
        for name in ('ash-fox', 'crystal-lizard', 'field-rabbit', 'giant',
                     'lantern-moth', 'reed-crawler', 'ridge-boar', 'stone-crab'):
            version = legacy.get(name, f'{name}-idle-v1') + '-eight-frames-v2'
            cases.append((name, f'standing-v1/down-left-v1/{name}-idle-v1', version, version + '-6fps'))
        cases.append(('slime', 'standing-v1/down-left-v1/slime-idle-v1', 'v1', 'v1'))
        for name, relative, png_version, meta_version in cases:
            with self.subTest(sheet=relative):
                prefix = f'assets/sprites/monsters/{relative}'
                png, meta = prefix + '.png', prefix + '.animation.json'
                actor = yaml.safe_load((root / f'ledger/actors/monster-{name}.yaml').read_text())
                migrated, = (row for row in actor['sprite_sheet_versions']['rows']
                             if row[4] == meta and any(entry['path'] == meta and entry['version'] == meta_version
                                 for entry in row[5].get('previousRegistrations', [])))
                previous = {e['path']: e for e in migrated[5]['previousRegistrations']}
                for path, old_version in ((png, png_version), (meta, meta_version)):
                    self.assertEqual(previous[path]['version'], old_version)
                    self.assertEqual(previous[path]['managementId'], assets[path]['managementId'])
                    self.assertEqual(assets[path]['version'], 'v1')
                # 최적화로 같은 경로의 이미지가 교체되어도 이관 당시의 두 버전은 일치해야 한다.
                images = {tuple(row[:2]): row for row in actor['image_versions']['rows']}
                self.assertEqual(assets[png]['sha256'], sha256((root / png).read_bytes()).hexdigest())
                prior, = (row for row in actor['sprite_sheet_versions']['rows']
                          if row[4] == meta and row[6] == previous[meta]['sha256'])
                for sheet in (prior, migrated):
                    image = images[tuple(sheet[2:4])]
                    self.assertEqual(image[2:4], [png, previous[png]['sha256']])
                for key, value in prior[5].items():
                    self.assertEqual(migrated[5][key], value)
                original = json.loads(projections[meta][previous[meta]['sha256']])
                confirmed = json.loads(projections[meta][migrated[6]])
                self.assertEqual(confirmed, dict(original, version='v1', historyId=migrated[5]['sheetHistoryId']))

    def test_confirmed_animation_versions_and_waypoint_history(self):
        import json
        from hashlib import sha256
        from asset_service.animation_projection import effect_bytes, project_ledger
        from asset_service.registrations import read_catalog

        asset_repository_root = Path(__file__).resolve().parents[1]
        animation_projections = project_ledger(asset_repository_root / 'ledger')
        active_animation_records = {entry['path']: entry for entry in read_catalog(asset_repository_root)['assets']
                                    if entry['path'].endswith('.animation.json')
                                    and entry['source'].get('lifecycle_status') != 'retired'}
        for current_animation_path, current_animation_entry in active_animation_records.items():
            current_animation_data = json.loads(animation_projections[current_animation_path][current_animation_entry['sha256']])
            self.assertEqual(current_animation_data['version'], current_animation_entry['version'], current_animation_path)
        waypoint_animation_path = 'assets/sprites/effects/waypoint/waypoint-guide-v1.animation.json'
        waypoint_animation_entry = active_animation_records[waypoint_animation_path]
        previous_animation_entry, = waypoint_animation_entry['source']['previousRegistrations']
        previous_animation_data = waypoint_animation_entry['source']['previousAnimationData']
        self.assertEqual(previous_animation_entry['path'], waypoint_animation_path)
        self.assertEqual(previous_animation_entry['managementId'], waypoint_animation_entry['managementId'])
        self.assertEqual(previous_animation_entry['sha256'], sha256(effect_bytes(previous_animation_data)).hexdigest())
        self.assertEqual(previous_animation_data['version'], '1')
        self.assertEqual(json.loads(animation_projections[waypoint_animation_path][waypoint_animation_entry['sha256']]),
                         dict(previous_animation_data, version='v1'))

    def test_map_indexes_and_waypoints_keep_v2_outside_runtime_tree(self):
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        entries = read_catalog(root)['assets']
        by_path = {row['path']: row for row in entries}
        indexes = ('city_layouts', 'field_tiles', 'field_waypoints', 'map_names', 'map_spawns')
        paths = [f'{folder}/index.yaml' for folder in indexes]
        waypoints = ('old-orchard', 'pebble-shore')
        paths.extend(f'field_waypoints/{name}.yaml' for name in waypoints)
        self.check_map_history(by_path, {name: 'v2' for name in paths}, 'v2')
        index = yaml.safe_load((root / 'assets/maps/field_waypoints/index.yaml').read_bytes())
        for name in waypoints:
            self.assertEqual(index['data']['includes']['maps'][name], name + '.yaml')

    def test_map_compound_versions_preserve_history_and_index_references(self):
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        by_path = {row['path']: row for row in read_catalog(root)['assets']}
        previous = {
            'city_layouts/grainstead.yaml': 'v3-grainstead-v19-billboard-blocking-v1',
            'city_layouts/iseulon.yaml': 'v7-billboard-blocking-v1',
            'city_layouts/reedhaven.yaml': 'v4-billboard-blocking-v1',
            'city_layouts/saltford.yaml': 'v3-billboard-blocking-v1',
            'city_layouts/stonewarm.yaml': 'v5-no-shield-v1',
            'field_tiles/boar-ridge.yaml': 'shared-material-codes-v2-contact-relocate-v2-root-ground-v1',
            'field_tiles/brine-bank.yaml': 'shared-material-codes-v2',
            'field_tiles/broken-quarry.yaml': 'shared-material-codes-v2-quarry-v1-contact-fit-v1-contact-fit-v1-contact-fit-v1-contact-fit-v1-contact-fit-v1-quarry-detail-v2-natural-v3-natural-v3-clear-sign-v1',
            'field_tiles/dawn-overlook.yaml': 'shared-material-codes-v2-dawn-v1-valley-v1-crossing-v1-ridge-v2-south-water-v3-ridge-v4-river-v5',
            'field_tiles/dry-creek.yaml': 'shared-material-codes-v2-creek-v1-creek-v1',
            'field_tiles/mill-ridge.yaml': 'shared-material-codes-v2',
            'field_tiles/wind-hills.yaml': 'shared-material-codes-v2',
            'map_names/clover-bank.yaml': 'v1-korean-name-v2',
            'map_spawns/dawn-overlook.yaml': 'ward-radius-reduced-v1-south-water-v3',
        }
        self.check_map_history(by_path, previous, 'compound')
        for relative in previous:
            folder, filename = relative.split('/')
            index = yaml.safe_load((root / 'assets/maps' / folder / 'index.yaml').read_bytes())
            group = 'layouts' if folder == 'city_layouts' else 'maps'
            self.assertEqual(index['data']['includes'][group][Path(filename).stem], filename)

    def test_terrain_v1_preserves_field_and_battlefield_versions(self):
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        by_path = {row['path']: row for row in read_catalog(root)['assets']}
        terrain = root / 'assets/maps/terrain'
        includes = yaml.safe_load((terrain / 'index.yaml').read_bytes())['data']['includes']
        previous = {
            'terrain/maps/boar-ridge.yaml': 'field-detail-v2',
            'terrain/maps/brine-bank.yaml': 'field-detail-v2',
            'terrain/maps/broken-quarry.yaml': 'field-detail-v2-quarry-v1-contact-fit-v1-contact-fit-v1-quarry-detail-v2-natural-v3-natural-v3',
            'terrain/maps/crystal-cut.yaml': 'field-detail-v2-detail-v1-footprints-v1',
            'terrain/maps/dawn-overlook.yaml': 'field-detail-v2-dawn-v1-valley-v1-ridge-v2-south-water-v3-ridge-v4-river-v5',
            'terrain/maps/mill-ridge.yaml': 'field-detail-v2',
            'terrain/maps/wind-hills.yaml': 'wind-hills-ridges-v3',
        }
        lake = {f'mist-lake-field-{n}' for n in (2, 3, 5, 7, 8, 11)}
        archived = root / 'assets/history/compound/maps/terrain/battlefields'
        names = {path.stem for path in archived.glob('*.yaml')}
        self.assertIn('meadow-guardian-ring', names)
        names.remove('meadow-guardian-ring')
        self.assertEqual(len(names), 142)
        self.assertTrue(lake <= names)
        for name in sorted(names):
            previous[f'terrain/battlefields/{name}.yaml'] = (
                'mist-lake-regions-v3' if name in lake else 'map-field-design-v2')
        for relative in previous:
            _, folder, filename = relative.split('/')
            self.assertEqual(includes[folder][Path(filename).stem], f'{folder}/{filename}')
        self.check_map_history(by_path, previous, 'compound')

    def test_confirmed_maps_use_v1_and_keep_compound_registrations(self):
        from asset_service.registrations import read_catalog

        root = Path(__file__).resolve().parents[1]
        by_path = {row['path']: row for row in read_catalog(root)['assets']}
        maps = root / 'assets/maps'
        runtime = {p for p in by_path if p.startswith('assets/maps/')}
        self.assertEqual(runtime, {p.relative_to(root).as_posix() for p in maps.rglob('*.yaml')})
        for path in runtime:
            self.assertEqual(by_path[path]['version'], 'v1', path)
            self.assertNotEqual(by_path[path]['source'].get('lifecycle_status'), 'retired', path)

        previous = {
            'battlefield_encounters.yaml': 'battlefield-retirement-v1',
            'field_tiles/ash-edge.yaml': '2026-10-20-ash-recovery-v1',
            'field_tiles/cinder-path.yaml': 'cinder-remodel-v1-basalt-ground-v1-ridge-remodel-v1-access-v1',
            'field_tiles/clover-bank.yaml': 'clover-remodel-v1',
            'field_tiles/codes.yaml': 'retire-stump-v1',
            'field_tiles/crystal-cut.yaml': 'crystal-remodel-v1-detail-v1-ore-v1-dense-v1-footprints-v1',
            'field_tiles/granary-flats.yaml': 'shared-material-codes-v1-granary-v1-wheat-v1',
            'field_tiles/grove.yaml': 'retire-stump-v1',
            'field_tiles/lantern-wood.yaml': 'retire-stump-v1',
            'field_tiles/meadow.yaml': 'shared-material-codes-v1',
            'field_tiles/mist-lake.yaml': 'shared-material-codes-v1',
            'field_tiles/moss-clearing.yaml': 'retire-stump-v1',
            'field_tiles/old-orchard.yaml': 'retire-stump-v1',
            'field_tiles/pebble-shore.yaml': 'field-objects-v1',
            'field_tiles/reed-crossing.yaml': 'shared-material-codes-v1',
            'field_tiles/root-trail.yaml': 'retire-stump-v1',
            'field_tiles/salt-flat.yaml': 'field-objects-v1',
            'field_tiles/silver-marsh.yaml': 'shared-material-codes-v1',
            'field_tiles/windrow-road.yaml': 'retire-stump-v1',
            'sprite-display-properties.yaml': '2026-10-20-complete-billboard-properties-v1',
            'terrain/battlefields/meadow-guardian-ring.yaml': 'battlefield-minimum-12-v1',
            'terrain/index.yaml': 'battlefield-retirement-v1',
            'terrain/maps/ash-edge.yaml': '2026-10-20-ash-recovery-v1',
            'terrain/maps/cinder-path.yaml': 'cinder-remodel-v1-ridge-remodel-v1-access-v1',
            'terrain/maps/clover-bank.yaml': 'clover-remodel-v1',
            'terrain/maps/dry-creek.yaml': 'v1-creek-v1-creek-v1',
            'terrain/maps/granary-flats.yaml': 'v1-granary-v1',
            'terrain/maps/grove.yaml': 'retire-stump-v1',
            'world-map.yaml': 'v1-compact-spacing-v1',
        }
        spawn_maps = (
            'ash-edge', 'boar-ridge', 'brine-bank', 'broken-quarry', 'cinder-path', 'clover-bank',
            'crystal-cut', 'dry-creek', 'granary-flats', 'grove', 'lantern-wood', 'meadow',
            'mill-ridge', 'mist-lake', 'moss-clearing', 'old-orchard', 'pebble-shore',
            'reed-crossing', 'root-trail', 'salt-flat', 'silver-marsh', 'wind-hills',
            'windrow-road',
        )
        for name in spawn_maps:
            previous[f'map_spawns/{name}.yaml'] = 'ward-radius-reduced-v1'
        self.check_map_history(by_path, previous, 'compound')
        for folder in ('map_spawns', 'field_tiles', 'terrain'):
            index = yaml.safe_load((maps / folder / 'index.yaml').read_bytes())
            for group in index['data']['includes'].values():
                for filename in group.values():
                    self.assertIn(f'assets/maps/{folder}/{filename}', runtime)

    def check_map_history(self, by_path, versions, archive):
        from hashlib import sha256

        root = Path(__file__).resolve().parents[1]
        for relative, version in versions.items():
            with self.subTest(path=relative):
                path = 'assets/maps/' + relative
                active = by_path[path]
                archived = by_path[f'assets/history/{archive}/maps/' + relative]
                self.assertEqual(active['version'], 'v1')
                self.assertNotEqual(active['source'].get('lifecycle_status'), 'retired')
                self.assertEqual(archived['version'], version)
                self.assertEqual(archived['source']['lifecycle_status'], 'retired')
                self.assertEqual(archived['source']['original_path'], path)
                for row in (active, archived):
                    raw = (root / row['path']).read_bytes()
                    self.assertEqual(sha256(raw).hexdigest(), row['sha256'])
                    self.assertEqual(row['managementId'], active['managementId'])
                    self.assertEqual(yaml.safe_load(raw)['managementId'], active['managementId'])


class MapPaletteReferenceTests(unittest.TestCase):
    def test_old_ground_keys_require_matching_active_v1_tiles(self):
        from unittest.mock import Mock, patch
        from asset_service.palette_store import read_palette_registration_layers

        def layers(path, management_id, source):
            connection = Mock()
            connection.execute.side_effect = [[], [
                dict(management_id=management_id, document=dict(path=path, source=source))
            ]]
            with patch('asset_service.palette_store.read_map_document_records', return_value={'data': {}}):
                return read_palette_registration_layers(connection)

        for folder, name in [('non-road', 'salt-flat-crust'), ('blocked', 'mist-lake-silver-water')]:
            path = f'assets/tiles/terrain/{folder}/{name}-v1.png'
            key = name + '-v2'
            identity = 'image.terrain.' + key
            active = layers(path, identity, {})
            self.assertIn(name + '-v1', active['ground'])
            self.assertIn(key, active['ground'])
            self.assertNotIn(key, active['cliff'])
            self.assertNotIn(key, layers(path, identity, {'lifecycle_status': 'retired'})['ground'])
            self.assertNotIn(key, layers(path, 'image.terrain.other', {})['ground'])

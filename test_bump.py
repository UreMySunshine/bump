import asyncio
import json
import os
import runpy
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

M = runpy.run_path(os.environ.get('BUMP_PATH', str(Path(__file__).with_name('bump'))), run_name='bump_test')
G = M['check_brew'].__globals__


class Detectors(unittest.TestCase):
    def setUp(self):
        override = patch.dict(G, UV_STANDALONE_PATH='/example/bin/uv')
        override.start()
        self.addCleanup(override.stop)

    def collect(self, fn, results):
        events = []
        with patch.object(G['shutil'], 'which', return_value=None), \
                patch.dict(G, _brew_update=lambda: None, command_json=lambda *a, **k: next(results)):
            M[fn](events.append)
        return [p for k, p in events if k == 'tool']

    def test_brew_complete_formula_cask_and_dependency(self):
        inventory = {'formulae': [
            {'name': 'fresh', 'installed': [{'version': '1.0', 'installed_on_request': True}]},
            {'name': 'dep', 'installed': [{'version': '1.0'}, {'version': '0.9'}]},
            {'name': 'agent-desktop', 'installed': [{'version': '1.0'}]},
            {'name': 'pinned', 'installed': [{'version': '1.0'}], 'pinned': True}],
            'casks': [{'token': 'app', 'name': ['App'], 'installed': '1.0'}]}
        old = {'formulae': [{'name': 'agent-desktop', 'current_version': '2.0'}, {'name': 'pinned', 'current_version': '2.0'}],
               'casks': [{'name': 'app', 'current_version': '2.0'}]}
        tools = self.collect('check_brew', iter([inventory, old]))
        self.assertEqual(len(tools), 5)
        self.assertEqual([t.name for t in tools if t.outdated], ['agent-desktop', 'app'])
        self.assertEqual(tools[2].update_cmd, ['brew', 'upgrade', 'agent-desktop'])
        self.assertTrue(tools[1].dependency)
        self.assertEqual(tools[1].local, '1.0, 0.9')

    def test_brew_updates_index_before_checking_outdated(self):
        from subprocess import CompletedProcess
        inventory = {'formulae': [
            {'name': 'omp', 'full_name': 'can1357/tap/omp',
             'installed': [{'version': '19.6.1', 'installed_on_request': True}]}],
            'casks': []}
        outdated = {'formulae': [{'name': 'can1357/tap/omp', 'current_version': '19.7.0'}], 'casks': []}
        calls = []

        def fake_run(cmd, timeout=None):
            calls.append(cmd)
            if cmd == ['brew', 'info', '--json=v2', '--installed']:
                return CompletedProcess(cmd, 0, json.dumps(inventory), '')
            if cmd == ['brew', 'update']:
                return CompletedProcess(cmd, 0, 'Already up-to-date.\n', '')
            if cmd == ['brew', 'outdated', '--json=v2']:
                return CompletedProcess(cmd, 0, json.dumps(outdated), '')
            self.fail('unexpected command: %r' % (cmd,))

        events = []
        with patch.dict(G, run=fake_run):
            M['check_brew'](events.append)
        self.assertEqual(calls, [
            ['brew', 'info', '--json=v2', '--installed'],
            ['brew', 'update'],
            ['brew', 'outdated', '--json=v2'],
        ])
        tool, = [p for k, p in events if k == 'tool']
        self.assertEqual((tool.name, tool.local, tool.latest), ('omp', '19.6.1', '19.7.0'))
        self.assertTrue(tool.outdated)

        # brew update 失败时跳过 brew outdated，并将本地清单保留为未知状态
        calls.clear()
        events = []

        def fake_run_fail(cmd, timeout=None):
            calls.append(cmd)
            if cmd == ['brew', 'info', '--json=v2', '--installed']:
                return CompletedProcess(cmd, 0, json.dumps(inventory), '')
            if cmd == ['brew', 'update']:
                return CompletedProcess(cmd, 1, '', 'Error: Failed to update tap\n')
            self.fail('brew update 失败后不应继续执行: %r' % (cmd,))

        with patch.dict(G, run=fake_run_fail):
            M['check_brew'](events.append)
        self.assertEqual(calls, [['brew', 'info', '--json=v2', '--installed'], ['brew', 'update']])
        tool, = [p for k, p in events if k == 'tool']
        self.assertEqual(tool.state, 'unknown')
        self.assertFalse(tool.outdated)
        self.assertIn('Failed to update tap', tool.reason)
        self.assertEqual(sum(k == 'error' for k, _ in events), 1)

    def test_npm_complete(self):
        tools = self.collect('check_npm', iter([
            {'dependencies': {'fresh': {'version': '1.0'}, '@scope/old': {'version': '1.0'},
                              'chrome-devtools-mcp': {'version': '1.0'}}},
            {'@scope/old': {'current': '1.0', 'latest': '2.0'},
             'chrome-devtools-mcp': {'current': '1.0', 'latest': '2.0'}}]))
        self.assertEqual(len(tools), 3)
        self.assertFalse(tools[0].outdated)
        self.assertTrue(tools[1].outdated)
        self.assertTrue(tools[2].outdated)
        self.assertEqual(tools[2].update_cmd, ['npm', 'install', '-g', 'chrome-devtools-mcp@latest'])

    def test_chrome_devtools_uses_the_node_installation_owning_its_executable(self):
        from tempfile import TemporaryDirectory
        package = 'chrome-devtools-mcp'
        with TemporaryDirectory() as directory:
            bindir = Path(directory)
            for name in ('npm', 'node', package):
                (bindir / name).touch()
            executables = {'npm': '/usr/local/bin/npm', package: str(bindir / package)}
            inventory = iter([{'dependencies': {package: {'version': '1.0'}}}, {},
                              {'dependencies': {package: {'version': '1.2'}}}, ['1.3']])
            events = []
            with patch.object(G['shutil'], 'which', side_effect=executables.get), \
                    patch.dict(G, command_json=lambda *a, **kw: next(inventory)):
                M['check_npm'](events.append)
            tool, = [p for k, p in events if k == 'tool']
            self.assertEqual((tool.local, tool.latest), ('1.2', '1.3'))
            self.assertTrue(tool.outdated)
            self.assertEqual(tool.update_cmd, [str(bindir / 'node'), str(bindir / 'npm'),
                                               'install', '-g', package + '@latest'])

    def test_vercel_tools_ignore_npm_lifecycle_scripts(self):
        packages = ('agent-browser', 'agent-desktop')
        tools = self.collect('check_npm', iter([
            {'dependencies': {name: {'version': '1.0'} for name in packages}},
            {name: {'latest': '2.0'} for name in packages},
        ]))
        self.assertEqual([tool.update_cmd for tool in tools],
                         [['npm', 'install', '-g', '--ignore-scripts', name + '@latest'] for name in packages])

    def test_agent_browser_uses_its_own_npm_with_scripts_disabled(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            bindir = Path(directory)
            for name in ('npm', 'node', 'agent-browser'):
                (bindir / name).touch()
            executables = {'npm': '/usr/local/bin/npm', 'agent-browser': str(bindir / 'agent-browser')}
            inventory = iter([{'dependencies': {}}, {},
                              {'dependencies': {'agent-browser': {'version': '0.42.0'}}}, ['0.43.0']])
            events = []
            with patch.object(G['shutil'], 'which', side_effect=executables.get), \
                    patch.dict(G, command_json=lambda *a, **kw: next(inventory)):
                M['check_npm'](events.append)
            tool, = [p for k, p in events if k == 'tool']
            self.assertEqual((tool.local, tool.latest), ('0.42.0', '0.43.0'))
            self.assertTrue(tool.outdated)
            self.assertEqual(tool.update_cmd, [str(bindir / 'node'), str(bindir / 'npm'),
                                               'install', '-g', '--ignore-scripts', 'agent-browser@latest'])

    def test_failed_update_check_preserves_inventory_as_unknown(self):
        for fn, inventory in [('check_npm', {'dependencies': {'demo': {'version': '1.0'}}}),
                              ('check_brew', {'formulae': [{'name': 'demo', 'installed': [{'version': '1.0'}]}]})]:
            calls = iter([inventory, RuntimeError('网络失败')])
            def result(*args, **kwargs):
                value = next(calls)
                if isinstance(value, Exception):
                    raise value
                return value
            events = []
            with patch.object(G['shutil'], 'which', return_value=None), \
                    patch.dict(G, _brew_update=lambda: None, command_json=result):
                M[fn](events.append)
            tool = next(p for k, p in events if k == 'tool')
            self.assertEqual(tool.state, 'unknown')
            self.assertFalse(tool.outdated)
            self.assertEqual(tool.local, '1.0')
            self.assertEqual(sum(k == 'group_done' for k, _ in events), 1)

    def test_command_failures_and_npm_code_one(self):
        from subprocess import CompletedProcess
        for code, stdout, allowed, fails in [(2, '{}', (0, 1), True), (0, '{"error":{"summary":"失败"}}', (0,), True),
                                            (0, '{"error":"连接超时"}', (0,), True),
                                            (1, '{}', (0, 1), False), (1, '', (0, 1), True)]:
            with patch.dict(G, run=lambda *a, **k: CompletedProcess([], code, stdout, '')):
                if fails:
                    with self.assertRaises(RuntimeError):
                        M['command_json'](['npm'], allowed)
                else:
                    self.assertEqual(M['command_json'](['npm'], allowed), {})

    def test_uv_verified_installation_route(self):
        from tempfile import TemporaryDirectory
        import subprocess
        with patch.object(G['shutil'], 'which', return_value=G['UV_STANDALONE_PATH']),              patch.object(G['os'].path, 'islink', return_value=False):
            command, description = M['uv_update_command']()
        self.assertEqual(command[-1], '/example/bin')
        self.assertIn('官方安装脚本', description)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            curl = root / 'curl'
            result = root / 'result'
            curl.write_text("#!/bin/sh\nfor last; do :; done\nprintf '%s\n' 'printf \"%s|%s\" \"$UV_INSTALL_DIR\" \"$UV_NO_MODIFY_PATH\" > \"$TEST_RESULT\"' > \"$last\"\n")
            curl.chmod(0o755)
            env = dict(os.environ, PATH=str(root) + ':/usr/bin:/bin', TEST_RESULT=str(result))
            completed = subprocess.run(command, env=env, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(result.read_text(), '/example/bin|1')
            result.unlink()
            curl.write_text('#!/bin/sh\nexit 22\n')
            completed = subprocess.run(command, env=env, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 22)
            self.assertFalse(result.exists())
        for executable, linked in [('/opt/homebrew/bin/uv', True),
                                   ('/other/bin/uv', False),
                                   (G['UV_STANDALONE_PATH'], True)]:
            with patch.object(G['shutil'], 'which', return_value=executable),                  patch.object(G['os'].path, 'islink', return_value=linked):
                self.assertEqual(M['uv_update_command']()[0], ['uv', 'self', 'update'])

    def test_uninstalled_standalone_tools_are_hidden(self):
        installed = {'uv': '/usr/bin/uv'}
        events = []
        with patch.object(G['shutil'], 'which', side_effect=installed.get), \
                patch.dict(G, SELF_SPECS=[s for s in G['SELF_SPECS'] if s[0] in ('uv', 'opencode')],
                           _cmd_version=lambda cmd: '1.0',
                           _discover_uv_tools=lambda: [],
                           http_text=lambda url: '{"info": {"version": "1.0"}}'):
            M['check_self'](events.append)
        self.assertEqual([p.key for k, p in events if k == 'tool'], ['uv'])
        self.assertEqual(sum(k == 'group_done' for k, _ in events), 1)

    def test_uv_tools_discovers_all_verified_tools_and_preserves_exact_pins(self):
        from subprocess import CompletedProcess
        inventory = (
            'browser-use v1.0.2 [required: ==1.0.2] (/uv/tools/browser-use)\n'
            '- browser-use (/uv/bin/browser-use)\n'
            '- browser-use-tui (/uv/bin/browser-use-tui)\n'
            'ruff v0.11.0 (/uv/tools/ruff)\n'
            '- ruff (/uv/bin/ruff)\n'
            'httpie v3.2.2 (/uv/tools/httpie)\n'
            '- http (/uv/bin/http)\n'
            'shadowed v1.0.0 (/uv/tools/shadowed)\n'
            '- shadowed (/uv/bin/shadowed)\n'
        )
        which_map = {
            'uv': '/uv/bin/uv',
            'browser-use': '/uv/bin/browser-use',
            'ruff': '/uv/bin/ruff',
            'http': '/uv/bin/http',
            'shadowed': '/pip/bin/shadowed',
        }
        pypi = {
            'https://pypi.org/pypi/browser-use/json': '{"info": {"version": "1.0.6"}}',
            'https://pypi.org/pypi/ruff/json': '{"info": {"version": "0.11.4"}}',
            'https://pypi.org/pypi/httpie/json': '{"info": {"version": "3.2.2"}}',
        }
        with patch.object(G['shutil'], 'which', side_effect=which_map.get), \
                patch.dict(G, run=lambda *a, **k: CompletedProcess([], 0, inventory)):
            discovered = M['_discover_uv_tools']()
        self.assertEqual(discovered, [
            ('browser-use', '1.0.2', True),
            ('ruff', '0.11.0', False),
            ('httpie', '3.2.2', False),
        ])
        with patch.dict(G, http_text=pypi.__getitem__):
            tools = {t.name: t for t in (M['_check_uv_tool'](*item) for item in discovered)}
        self.assertEqual(tools['browser-use'].key, 'browser-use')
        self.assertEqual(tools['browser-use'].update_cmd, ['uv', 'tool', 'install', 'browser-use==1.0.6'])
        self.assertTrue(tools['browser-use'].outdated)
        self.assertEqual(tools['ruff'].key, 'uv:ruff')
        self.assertEqual(tools['ruff'].update_cmd, ['uv', 'tool', 'upgrade', 'ruff'])
        self.assertTrue(tools['ruff'].outdated)
        self.assertFalse(tools['httpie'].outdated)

        # 未固定版本的 browser-use 使用 uv tool upgrade
        with patch.dict(G, http_text=pypi.__getitem__):
            unpinned = M['_check_uv_tool']('browser-use', '1.0.2', False)
        self.assertEqual(unpinned.update_cmd, ['uv', 'tool', 'upgrade', 'browser-use'])

    def test_oh_my_zsh_and_custom_plugins_check_and_update(self):
        import subprocess
        from tempfile import TemporaryDirectory

        def git(cwd, *args):
            return subprocess.run(
                ['git', '-C', str(cwd), *args],
                check=True, capture_output=True, text=True,
                env=dict(os.environ, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='t@e.st',
                         GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='t@e.st'),
            ).stdout.strip()

        with TemporaryDirectory() as directory:
            root = Path(directory)
            # 1. 创建远程 bare 仓库与本地克隆（模拟 Oh My Zsh）
            omz_remote = root / 'omz-remote.git'
            omz_work = root / 'omz-work'
            omz_dir = root / 'oh-my-zsh'
            git(root, 'init', '--bare', '-b', 'master', str(omz_remote))
            git(root, 'clone', str(omz_remote), str(omz_work))
            (omz_work / 'oh-my-zsh.sh').write_text('# omz\n')
            (omz_work / 'tools').mkdir()
            (omz_work / 'tools' / 'upgrade.sh').write_text('#!/usr/bin/env zsh\nexit 0\n')
            git(omz_work, 'add', '.')
            git(omz_work, 'commit', '-m', 'init')
            git(omz_work, 'push', '-u', 'origin', 'master')
            git(root, 'clone', str(omz_remote), str(omz_dir))
            initial_sha = git(omz_dir, 'rev-parse', 'HEAD')

            real_which = G['shutil'].which
            which_with_zsh = lambda cmd, *a, **k: '/usr/bin/zsh' if cmd == 'zsh' else real_which(cmd, *a, **k)

            # 同步状态：未过期
            with patch.dict(os.environ, {'ZSH': str(omz_dir)}), \
                    patch.object(G['shutil'], 'which', side_effect=which_with_zsh):
                tool = M['_check_oh_my_zsh']()
            self.assertEqual((tool.key, tool.name, tool.local, tool.latest),
                             ('oh-my-zsh', 'Oh My Zsh', initial_sha[:7], initial_sha[:7]))
            self.assertFalse(tool.outdated)
            self.assertEqual(tool.update_cmd, ['zsh', str(omz_dir / 'tools' / 'upgrade.sh'), '-v', 'minimal'])

            # 远程新增提交：判定可更新
            (omz_work / 'oh-my-zsh.sh').write_text('# omz v2\n')
            git(omz_work, 'commit', '-am', 'v2')
            git(omz_work, 'push', 'origin', 'master')
            new_sha = git(omz_work, 'rev-parse', 'HEAD')
            with patch.dict(os.environ, {'ZSH': str(omz_dir)}), \
                    patch.object(G['shutil'], 'which', side_effect=which_with_zsh):
                tool = M['_check_oh_my_zsh']()
            self.assertTrue(tool.outdated)
            self.assertEqual((tool.local, tool.latest), (initial_sha[:7], new_sha[:7]))

            # 2. 自定义插件（git 仓库 + 非 git 目录）
            plugin_remote = root / 'plugin-remote.git'
            plugin_work = root / 'plugin-work'
            custom_plugins = omz_dir / 'custom' / 'plugins'
            custom_plugins.mkdir(parents=True)
            (custom_plugins / 'example').mkdir()
            git(root, 'init', '--bare', '-b', 'main', str(plugin_remote))
            git(root, 'clone', str(plugin_remote), str(plugin_work))
            (plugin_work / 'demo.plugin.zsh').write_text('# v1\n')
            git(plugin_work, 'add', '.')
            git(plugin_work, 'commit', '-m', 'v1')
            git(plugin_work, 'push', '-u', 'origin', 'main')
            plugin_dir = custom_plugins / 'zsh-syntax-highlighting'
            git(root, 'clone', str(plugin_remote), str(plugin_dir))

            with patch.dict(os.environ, {'ZSH': str(omz_dir)}, clear=False):
                os.environ.pop('ZSH_CUSTOM', None)
                discovered = M['_discover_omz_custom']()
            self.assertEqual([(k, d.name) for k, _, d in discovered],
                             [('plugins', 'zsh-syntax-highlighting')])

            # 远程更新后检测并执行 pull --ff-only
            (plugin_work / 'demo.plugin.zsh').write_text('# v2\n')
            git(plugin_work, 'commit', '-am', 'v2')
            git(plugin_work, 'push', 'origin', 'main')
            plugin_new = git(plugin_work, 'rev-parse', 'HEAD')
            tool = M['_check_omz_custom']('plugins', 'Oh My Zsh 自定义插件', plugin_dir)
            self.assertTrue(tool.outdated)
            self.assertEqual(tool.latest, plugin_new[:7])
            self.assertEqual(tool.update_cmd, ['git', '-C', str(plugin_dir), 'pull', '--ff-only', 'origin', 'main'])
            ok, _ = M['run_update'](tool)
            self.assertTrue(ok)
            self.assertEqual(git(plugin_dir, 'rev-parse', 'HEAD'), plugin_new)

            # 本地领先远程：不判定为可更新
            (plugin_dir / 'local.txt').write_text('ahead\n')
            git(plugin_dir, 'add', 'local.txt')
            git(plugin_dir, 'commit', '-m', 'local ahead')
            ahead_tool = M['_check_omz_custom']('plugins', 'Oh My Zsh 自定义插件', plugin_dir)
            self.assertFalse(ahead_tool.outdated)

            # 分离 HEAD：标记未知
            git(plugin_dir, 'checkout', '--detach', 'HEAD')
            detached_tool = M['_check_omz_custom']('plugins', 'Oh My Zsh 自定义插件', plugin_dir)
            self.assertEqual(detached_tool.state, 'unknown')
            self.assertFalse(detached_tool.outdated)

    def test_nvm_checks_github_release_and_updates_via_git_checkout(self):
        import subprocess
        from tempfile import TemporaryDirectory

        def git(cwd, *args):
            return subprocess.run(
                ['git', '-C', str(cwd), *args],
                check=True, capture_output=True, text=True,
                env=dict(os.environ, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='t@e.st',
                         GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='t@e.st'),
            ).stdout.strip()

        with TemporaryDirectory() as directory:
            root = Path(directory)
            remote = root / 'nvm-remote.git'
            work = root / 'nvm-work'
            nvm_dir = root / 'nvm'
            git(root, 'init', '--bare', '-b', 'master', str(remote))
            git(root, 'clone', str(remote), str(work))
            (work / 'nvm.sh').write_text('# nvm 0.40.4\n')
            git(work, 'add', '.')
            git(work, 'commit', '-m', 'v0.40.4')
            git(work, 'tag', 'v0.40.4')
            git(work, 'push', '-u', 'origin', 'master', '--tags')
            git(root, 'clone', str(remote), str(nvm_dir))
            git(nvm_dir, 'checkout', 'v0.40.4')

            # 远程发布 v0.42.0
            (work / 'nvm.sh').write_text('# nvm 0.42.0\n')
            git(work, 'commit', '-am', 'v0.42.0')
            git(work, 'tag', 'v0.42.0')
            git(work, 'push', 'origin', 'master', '--tags')

            with patch.dict(os.environ, {'NVM_DIR': str(nvm_dir)}), \
                    patch.dict(G, _github_latest_tag=lambda repo: 'v0.42.0'):
                tool = M['_check_nvm']()
            self.assertEqual((tool.key, tool.name, tool.local, tool.latest),
                             ('nvm', 'nvm', 'v0.40.4', 'v0.42.0'))
            self.assertTrue(tool.outdated)
            ok, msg = M['run_update'](tool)
            self.assertTrue(ok, msg)
            self.assertEqual(git(nvm_dir, 'describe', '--tags', '--exact-match'), 'v0.42.0')

            # 未安装（无 .git）返回 None
            plain_dir = root / 'not-git'
            plain_dir.mkdir()
            (plain_dir / 'nvm.sh').write_text('# plain\n')
            with patch.dict(os.environ, {'NVM_DIR': str(plain_dir)}):
                self.assertIsNone(M['_check_nvm']())

    def test_starship_checks_standalone_release_and_skips_package_managers(self):
        import subprocess
        from tempfile import TemporaryDirectory
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'starship')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            standalone = bin_dir / 'starship'
            standalone.touch()

            with patch.object(G['shutil'], 'which', return_value=str(standalone)), \
                    patch.dict(G, _cmd_version=lambda cmd: 'starship 1.28.0\nbranch:\nbuild_time:2026',
                               _github_latest_tag=lambda repo: 'v1.28.1'):
                tool = M['_check_one'](spec)
            self.assertEqual((tool.local, tool.latest), ('starship 1.28.0', '1.28.1'))
            self.assertTrue(tool.outdated)
            self.assertEqual(tool.update_cmd[-1], str(bin_dir.resolve()))

            # 验证更新脚本以 -y -b <原目录> 调用下载的安装脚本
            fake_bin = root / 'fake'
            fake_bin.mkdir()
            result = root / 'result'
            curl = fake_bin / 'curl'
            curl.write_text("#!/bin/sh\nfor last; do :; done\nprintf '%s\n' 'printf \"%s\" \"$*\" > \"$TEST_RESULT\"' > \"$last\"\n")
            curl.chmod(0o755)
            completed = subprocess.run(
                tool.update_cmd,
                env=dict(os.environ, PATH=str(fake_bin) + ':/usr/bin:/bin', TEST_RESULT=str(result)),
                capture_output=True, text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(result.read_text(), '-y -b %s' % bin_dir.resolve())

            for managed_parts in [
                ('opt', 'homebrew', 'Cellar', 'starship', '1.28.1', 'bin', 'starship'),
                ('opt', 'homebrew', 'Caskroom', 'starship', '1.28.1', 'starship'),
                ('home', '.cargo', 'bin', 'starship'),
            ]:
                managed_target = root.joinpath(*managed_parts)
                managed_target.parent.mkdir(parents=True, exist_ok=True)
                managed_target.touch()
                with self.subTest(managed=managed_parts), \
                        patch.object(G['shutil'], 'which', return_value=str(managed_target)):
                    self.assertIsNone(M['_check_one'](spec))

    def test_github_latest_tag_parses_redirect_and_rejects_invalid(self):
        import urllib.error
        G['_http_cache'].clear()

        def make_opener(location):
            opener = Mock()
            opener.open.side_effect = urllib.error.HTTPError(
                'https://github.com/nvm-sh/nvm/releases/latest', 302, 'Found',
                {'Location': location}, None,
            )
            return opener

        with patch.object(G['urllib'].request, 'build_opener',
                          return_value=make_opener('https://github.com/nvm-sh/nvm/releases/tag/v0.42.0')):
            self.assertEqual(M['_github_latest_tag']('nvm-sh/nvm'), 'v0.42.0')

        G['_http_cache'].clear()
        for bad_location in ('https://github.com/demo/repo/releases',
                             'https://github.com/demo/repo/releases/tag/nightly'):
            with self.subTest(location=bad_location), \
                    patch.object(G['urllib'].request, 'build_opener', return_value=make_opener(bad_location)):
                with self.assertRaises(RuntimeError):
                    M['_github_latest_tag']('demo/repo')

    def test_claude_checks_native_release_channel_and_npm_fallback(self):
        from tempfile import TemporaryDirectory
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'claude')
        with TemporaryDirectory() as directory:
            config_dir = Path(directory)
            for configured, expected_channel, latest in [
                (None, 'latest', '2.1.341\n'),
                ({'autoUpdatesChannel': 'stable'}, 'stable', '2.1.332\n'),
                ({'autoUpdatesChannel': 'other'}, 'latest', '2.1.341\n'),
            ]:
                settings = config_dir / 'settings.json'
                if configured is None:
                    settings.unlink(missing_ok=True)
                else:
                    settings.write_text(json.dumps(configured))
                with self.subTest(configured=configured), \
                        patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(config_dir)}), \
                        patch.object(G['shutil'], 'which', return_value='/Users/demo/.local/bin/claude'):
                    http = Mock(return_value=latest)
                    with patch.dict(G, _cmd_version=lambda cmd: '2.1.340 (Claude Code)', http_text=http):
                        tool = M['_check_one'](spec)
                http.assert_called_once_with(
                    'https://downloads.claude.ai/claude-code-releases/%s' % expected_channel)
                self.assertEqual((tool.local, tool.latest), ('2.1.340 (Claude Code)', latest.strip()))
                self.assertEqual(tool.outdated, expected_channel == 'latest')
                self.assertEqual(tool.update_cmd, ['claude', 'update'])

            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(config_dir)}), \
                    patch.object(G['shutil'], 'which', return_value='/Users/demo/.local/bin/claude'), \
                    patch.dict(G, _cmd_version=lambda cmd: '2.1.340 (Claude Code)',
                               http_text=lambda url: '<html>error</html>'):
                tool = M['_check_one'](spec)
            self.assertEqual(tool.state, 'unknown')
            self.assertFalse(tool.outdated)

            npm_bin = config_dir / 'node_modules' / '@anthropic-ai' / 'claude-code' / 'cli.js'
            npm_bin.parent.mkdir(parents=True)
            npm_bin.touch()
            npm = Mock(return_value='2.1.345')
            with patch.object(G['shutil'], 'which', return_value=str(npm_bin)), \
                    patch.dict(G, _cmd_version=lambda cmd: '2.1.340 (Claude Code)', npm_latest=npm):
                tool = M['_check_one'](spec)
            npm.assert_called_once_with('@anthropic-ai/claude-code')
            self.assertEqual(tool.latest, '2.1.345')
            self.assertTrue(tool.outdated)

    def test_codex_checks_standalone_release_and_skips_package_managers(self):
        from tempfile import TemporaryDirectory
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'codex')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            standalone_target = root / '.codex' / 'packages' / 'standalone' / 'releases' / '0.177.4' / 'bin' / 'codex'
            standalone_target.parent.mkdir(parents=True)
            standalone_target.touch()
            standalone_link = root / '.local' / 'bin' / 'codex'
            standalone_link.parent.mkdir(parents=True)
            standalone_link.symlink_to(standalone_target)

            http = Mock(return_value='{"tag_name": "rust-v0.178.0", "assets": []}')
            with patch.object(G['shutil'], 'which', return_value=str(standalone_link)), \
                    patch.dict(G, _cmd_version=lambda cmd: 'codex-cli 0.177.4', http_text=http):
                tool = M['_check_one'](spec)
            http.assert_called_once_with('https://releases.openai.com/codex/channels/latest')
            self.assertEqual((tool.local, tool.latest), ('codex-cli 0.177.4', '0.178.0'))
            self.assertTrue(tool.outdated)
            self.assertEqual(tool.update_cmd, ['codex', 'update'])

            with patch.object(G['shutil'], 'which', return_value=str(standalone_link)), \
                    patch.dict(G, _cmd_version=lambda cmd: 'codex-cli 0.178.0',
                               http_text=lambda url: '{"tag_name": "rust-v0.178.0"}'):
                tool = M['_check_one'](spec)
            self.assertFalse(tool.outdated)

            with patch.object(G['shutil'], 'which', return_value=str(standalone_link)), \
                    patch.dict(G, _cmd_version=lambda cmd: 'codex-cli 0.177.4',
                               http_text=lambda url: '{"tag_name": "invalid"}'):
                tool = M['_check_one'](spec)
            self.assertEqual(tool.state, 'unknown')
            self.assertFalse(tool.outdated)

            for managed_parts in [
                ('opt', 'homebrew', 'Caskroom', 'codex', '0.177.4', 'codex'),
                ('opt', 'homebrew', 'Cellar', 'codex', '0.177.4', 'bin', 'codex'),
                ('lib', 'node_modules', '@openai', 'codex', 'bin', 'codex.js'),
            ]:
                managed_target = root.joinpath(*managed_parts)
                managed_target.parent.mkdir(parents=True, exist_ok=True)
                managed_target.touch()
                with self.subTest(managed=managed_parts), \
                        patch.object(G['shutil'], 'which', return_value=str(managed_target)):
                    self.assertIsNone(M['_check_one'](spec))

        with patch.object(G['shutil'], 'which', return_value=None):
            self.assertIsNone(M['_check_one'](spec))

    def test_agy_checks_the_mac_release_for_the_current_architecture(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'agy')
        for machine, arch in [('arm64', 'arm64'), ('x86_64', 'amd64')]:
            with self.subTest(machine=machine), patch.object(G['shutil'], 'which', return_value='/bin/agy'), \
                    patch.object(G['sys'], 'platform', 'darwin'), \
                    patch.object(G['os'], 'uname', return_value=SimpleNamespace(machine=machine), create=True):
                local = Mock(return_value='1.5.21')
                manifest = Mock(return_value='{"version": "1.5.22"}')
                with patch.dict(G, _cmd_version=local, http_text=manifest):
                    tool = M['_check_one'](spec)
                local.assert_called_once_with(['agy', '--version'])
                manifest.assert_called_once_with(
                    'https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_%s.json' % arch)
                self.assertEqual((tool.local, tool.latest), ('1.5.21', '1.5.22'))
                self.assertTrue(tool.outdated)
                self.assertEqual(tool.update_cmd, ['agy', 'update'])
        with patch.object(G['shutil'], 'which', return_value=None):
            self.assertIsNone(M['_check_one'](spec))

    def test_agy_does_not_offer_updates_for_an_invalid_manifest(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'agy')
        with patch.object(G['shutil'], 'which', return_value='/bin/agy'), \
                patch.object(G['sys'], 'platform', 'darwin'), \
                patch.object(G['os'], 'uname', return_value=SimpleNamespace(machine='arm64'), create=True), \
                patch.dict(G, _cmd_version=lambda cmd: '1.5.21', http_text=lambda url: '{"version": "build 999"}'):
            tool = M['_check_one'](spec)
        self.assertEqual(tool.state, 'unknown')
        self.assertEqual(tool.local, '1.5.21')
        self.assertFalse(tool.outdated)

    def test_cua_driver_uses_its_selected_channel(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'cua-driver')
        release = {'current_version': '0.53.0-nightly.1', 'latest_version': '0.53.0-nightly.2',
                   'update_available': True}
        with patch.object(G['shutil'], 'which', return_value='/cua-driver'), patch.dict(
            G, _cmd_version=lambda cmd: 'cua-driver 0.53.0-nightly.1',
            command_json=lambda cmd: release,
        ):
            tool = M['_check_one'](spec)
        self.assertEqual((tool.local, tool.latest), ('0.53.0-nightly.1', '0.53.0-nightly.2'))
        self.assertTrue(tool.outdated)
        self.assertEqual(tool.update_cmd, ['cua-driver', 'update', '--apply'])

    def test_fx_checks_release_channel_and_uses_its_own_upgrade(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'fx')
        config = Mock(return_value={'kind': 'config', 'entries': [
            {'key': 'update_channel', 'value': 'stable', 'origin': 'default'}]})
        release = Mock(return_value='v0.0.21\n')
        with patch.object(G['shutil'], 'which', return_value='/Users/demo/.local/bin/fx'), \
                patch.dict(G, _cmd_version=lambda cmd: '0.0.20', command_json=config,
                           http_text=release):
            tool = M['_check_one'](spec)
        config.assert_called_once_with(['fx', 'config', 'get', 'update_channel', '--json'])
        release.assert_called_once_with('https://releases.fx.sh/latest.txt')
        self.assertEqual((tool.local, tool.latest), ('0.0.20', '0.0.21'))
        self.assertTrue(tool.outdated)
        self.assertEqual(tool.update_cmd, ['fx', 'upgrade'])

        with patch.object(G['shutil'], 'which', return_value='/Users/demo/.local/bin/fx'), \
                patch.dict(G, _cmd_version=lambda cmd: '0.0.20', command_json=config,
                           http_text=lambda url: 'v0.0.20\n'):
            tool = M['_check_one'](spec)
        self.assertFalse(tool.outdated)

        with patch.object(G['shutil'], 'which', return_value=None):
            self.assertIsNone(M['_check_one'](spec))

    def test_fx_dev_channel_compares_commit_revision(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'fx')
        config = {'kind': 'config', 'entries': [
            {'key': 'update_channel', 'value': 'dev', 'origin': 'profile'}]}
        manifest = json.dumps({'version': '0.0.20',
                               'commit': '7a0afb6cbd34985d788518dc5a98c1d62ad4bc35',
                               'build': 5743})
        release = Mock(return_value=manifest)
        with patch.object(G['shutil'], 'which', return_value='/fx'), \
                patch.dict(G, _cmd_version=lambda cmd: '0.0.20-7a0afb6 (dev)',
                           command_json=lambda cmd: config, http_text=release):
            tool = M['_check_one'](spec)
        release.assert_called_once_with('https://releases.fx.sh/dev.json')
        self.assertEqual((tool.local, tool.latest),
                         ('0.0.20-7a0afb6 (dev)', '0.0.20-7a0afb6 (dev)'))
        self.assertFalse(tool.outdated)

        for local in ('0.0.20-1111111 (dev)', '0.0.20'):
            with self.subTest(local=local), \
                    patch.object(G['shutil'], 'which', return_value='/fx'), \
                    patch.dict(G, _cmd_version=lambda cmd, value=local: value,
                               command_json=lambda cmd: config, http_text=release):
                tool = M['_check_one'](spec)
            self.assertTrue(tool.outdated)

    def test_fx_invalid_release_marks_unknown(self):
        spec = next(s for s in G['SELF_SPECS'] if s[0] == 'fx')
        stable = {'kind': 'config', 'entries': [
            {'key': 'update_channel', 'value': 'stable'}]}
        with patch.object(G['shutil'], 'which', return_value='/fx'), \
                patch.dict(G, _cmd_version=lambda cmd: '0.0.20',
                           command_json=lambda cmd: stable,
                           http_text=lambda url: 'build 999\n'):
            tool = M['_check_one'](spec)
        self.assertEqual((tool.state, tool.local), ('unknown', '0.0.20'))
        self.assertFalse(tool.outdated)

        dev = {'kind': 'config', 'entries': [
            {'key': 'update_channel', 'value': 'dev'}]}
        with patch.object(G['shutil'], 'which', return_value='/fx'), \
                patch.dict(G, _cmd_version=lambda cmd: '0.0.20-7a0afb6 (dev)',
                           command_json=lambda cmd: dev,
                           http_text=lambda url: '{"version": "0.0.20", "commit": "bad"}'):
            tool = M['_check_one'](spec)
        self.assertEqual(tool.state, 'unknown')
        self.assertFalse(tool.outdated)

    def test_cua_driver_update_skips_agent_setup_and_preserves_https_proxy(self):
        tool = M['Tool']('cua-driver', 'self', 'cua-driver')
        tool.update_cmd = [sys.executable, '-c',
                           'from os import environ; print(environ["HTTPS_PROXY"], '
                           'environ["CUA_DRIVER_RS_NO_MODIFY_PATH"], environ["CUA_DRIVER_NO_CONNECT"])']
        system_proxy = 'http://127.0.0.1:8888'
        for configured in (None, 'http://127.0.0.1:8080'):
            with self.subTest(configured=configured), patch.dict(
                os.environ, {'HTTPS_PROXY': configured} if configured else {}, clear=True,
            ), patch.object(G['urllib'].request, 'getproxies', return_value={'https': system_proxy}):
                self.assertEqual(M['run_update'](tool), (True, '%s 1 1' % (configured or system_proxy)))

    def test_version_baseline(self):
        self.assertTrue(M['is_newer']('1.29.2', 'rustup 1.29.1'))
        self.assertFalse(M['is_newer']('1.0', '1.0.0'))
        self.assertTrue(M['is_newer']('2026-10-20', '2026-09-25'))

    def test_update_output_streams_before_exit_and_preserves_failure(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            gate = Path(directory) / 'continue'
            tool = M['Tool']('demo', 'npm', 'demo')
            tool.update_cmd = [sys.executable, '-u', '-c',
                'import pathlib,sys,time; print("Downloading demo\\r", flush=True); '
                'gate=pathlib.Path(sys.argv[1]); '
                '\nwhile not gate.exists(): time.sleep(0.01)\n'
                'print("Installing demo", flush=True); print("permission denied", flush=True); sys.exit(1)', str(gate)]
            downloading = threading.Event()
            lines, result = [], []
            def output(line):
                lines.append(line)
                downloading.set()
            worker = threading.Thread(target=lambda: result.append(M['run_update'](tool, output)))
            worker.start()
            try:
                self.assertTrue(downloading.wait(5))
                self.assertTrue(worker.is_alive())
                self.assertEqual(M['update_stage'](lines[0]), '正在下载')
            finally:
                gate.touch()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(M['update_stage'](lines[1]), '正在安装')
            self.assertIsNone(M['update_stage']('checking version'))
            self.assertFalse(result[0][0])
            self.assertIn('permission denied', result[0][1])

    def test_update_timeout_keeps_output(self):
        tool = M['Tool']('demo', 'npm', 'demo')
        tool.update_cmd = [sys.executable, '-u', '-c',
                           'import time; print("Downloading demo", flush=True); time.sleep(5)']
        with patch.dict(G, UPDATE_TIMEOUT=0.3):
            ok, message = M['run_update'](tool)
        self.assertFalse(ok)
        self.assertIn('更新超时', message)
        self.assertIn('Downloading demo', message)

    def test_cli_update_command_updates_outdated_tools_and_reports_failures(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr

        fresh = M['Tool']('brew:fresh', 'brew', 'fresh', ['brew', 'upgrade', 'fresh'])
        fresh.local, fresh.latest = '1.0', '1.0'
        outdated_ok = M['Tool']('self:claude', 'self', 'Claude Code', ['claude', 'update'])
        outdated_ok.local, outdated_ok.latest = '2.1.340 (Claude Code)', '2.1.341'
        outdated_fail = M['Tool']('npm:demo', 'npm', 'demo', ['npm', 'install', '-g', 'demo@latest'])
        outdated_fail.local, outdated_fail.latest = '1.0', '2.0'

        # 无可更新项时返回 0 且不调用 run_update
        buf = io.StringIO()
        with patch.dict(G, gather_blocking=lambda cb=None: ([fresh], []),
                        run_update=lambda *a: self.fail('无可更新项时不应执行升级')), \
                redirect_stdout(buf):
            code = M['main'](['update', '--no-color'])
        self.assertEqual(code, 0)
        self.assertIn('没有需要更新的项目', buf.getvalue())

        # 有可更新项且全部成功时返回 0
        called = []
        def fake_ok(tool, on_output=None):
            called.append(tool.name)
            if on_output:
                on_output('Installing update')
            return True, 'done'
        buf = io.StringIO()
        with patch.dict(G, gather_blocking=lambda cb=None: ([fresh, outdated_ok], []), run_update=fake_ok), \
                redirect_stdout(buf):
            code = M['main'](['update', '--no-color'])
        self.assertEqual(code, 0)
        self.assertEqual(called, ['Claude Code'])
        self.assertIn('1 成功', buf.getvalue())
        self.assertNotIn('\x1b[', buf.getvalue())

        # 部分失败时不中断其余项目，打印失败详情并返回 1
        called = []
        def fake_mixed(tool, on_output=None):
            called.append(tool.name)
            if tool.name == 'demo':
                return False, 'permission denied'
            return True, 'ok'
        buf = io.StringIO()
        with patch.dict(G, gather_blocking=lambda cb=None: ([fresh, outdated_fail, outdated_ok], []),
                        run_update=fake_mixed), \
                redirect_stdout(buf):
            code = M['main'](['update', '--no-color'])
        self.assertEqual(code, 1)
        self.assertEqual(called, ['demo', 'Claude Code'])
        output = buf.getvalue()
        self.assertIn('1 成功', output)
        self.assertIn('1 失败', output)
        self.assertIn('permission denied', output)
        self.assertIn('npm install -g demo@latest', output)

        # update 与 --check / --json 互斥
        for bad_argv in (['update', '--check'], ['update', '--json']):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
                M['main'](bad_argv)
            self.assertEqual(ctx.exception.code, 2)


class Interface(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tempfile import TemporaryDirectory
        self.config = TemporaryDirectory()
        self.addCleanup(self.config.cleanup)
        override = patch.dict(os.environ, XDG_CONFIG_HOME=self.config.name)
        override.start()
        self.addCleanup(override.stop)

    async def test_invalid_theme_preferences(self):
        path = M['preferences_path']()
        path.parent.mkdir(parents=True)
        for contents in ['broken json', '[]', '{"theme":"unsupported"}']:
            path.write_text(contents)
            self.assertEqual(M['load_theme_mode'](), 'dark')
        M['save_theme_mode']('terminal')
        self.assertEqual(M['load_theme_mode'](), 'terminal')

    async def test_enter_opens_then_confirms_update(self):
        tool = M['Tool']('demo', 'npm', 'demo')
        tool.local, tool.latest = '1', '2'
        def collect(publish):
            publish(('tool', tool))
            for group in M['GROUPS']:
                publish(('group_done', group))
        with patch.dict(G, collect=collect):
            app = M['BumpApp']()
            with patch.object(app, 'begin_update') as update:
                async with app.run_test(size=(140, 40)) as pilot:
                    await pilot.pause()
                    await pilot.press('space', 'enter')
                    self.assertIsInstance(app.screen, M['ConfirmUpdate'])
                    update.assert_not_called()
                    await pilot.press('enter')
                    await pilot.pause()
                    update.assert_called_once_with([tool])
                    app.action_request_update()
                    await pilot.pause()
                    await pilot.press('escape')
                    self.assertEqual(update.call_count, 1)

    async def test_update_progress_success_and_failure(self):
        import threading
        gates = [threading.Event(), threading.Event()]
        started = [threading.Event(), threading.Event()]
        installing = threading.Event()
        finish_install = threading.Event()
        targets = []
        for i in range(2):
            tool = M['Tool'](str(i), 'npm', 'demo-' + str(i))
            tool.local, tool.latest = '1', '2'
            targets.append(tool)
        def collect(publish):
            for tool in targets:
                publish(('tool', tool))
            for group in M['GROUPS']:
                publish(('group_done', group))
        def update(tool, on_output):
            i = targets.index(tool)
            on_output("Downloading demo-" + str(i))
            started[i].set()
            gates[i].wait(5)
            if not i:
                on_output('Installing demo-0')
                installing.set()
                finish_install.wait(5)
            if i:
                raise RuntimeError('模拟失败')
            return True, ''
        with patch.dict(G, collect=collect, run_update=update):
            app = M['BumpApp']()
            async with app.run_test(size=(140, 40)) as pilot:
                try:
                    await pilot.pause()
                    app.begin_update(targets)
                    await pilot.pause()
                    progress = app.query_one('#update-items')
                    self.assertTrue(started[0].is_set())
                    self.assertEqual(str(progress.get_cell('0', 'stage')), '正在下载')
                    self.assertEqual(str(progress.get_cell('1', 'stage')), '等待更新')
                    self.assertTrue(app.query_one('#update-progress-box').display)
                    gates[0].set()
                    for _ in range(30):
                        await pilot.pause(0.05)
                        if installing.is_set() and str(progress.get_cell('0', 'stage')) == '正在安装':
                            break
                    self.assertEqual(str(progress.get_cell('0', 'stage')), '正在安装')
                    self.assertEqual(str(progress.get_cell('1', 'stage')), '等待更新')
                    await pilot.resize_terminal(90, 28)
                    await pilot.pause()
                    self.assertGreater(progress.size.height, 2)
                    self.assertLessEqual(progress.region.bottom, 28)
                    finish_install.set()
                    for _ in range(30):
                        await pilot.pause(0.05)
                        if started[1].is_set() and str(progress.get_cell('0', 'stage')) == '更新成功':
                            break
                    self.assertEqual(str(progress.get_cell('0', 'stage')), '更新成功')
                    self.assertEqual(str(progress.get_cell('1', 'stage')), '正在下载')
                    app.action_theme_toggle()
                    self.assertEqual(str(progress.get_cell('0', 'stage')), '更新成功')
                    gates[1].set()
                    for _ in range(30):
                        await pilot.pause(0.05)
                        if not app.updating:
                            break
                    self.assertFalse(app.updating)
                    self.assertIsInstance(app.screen, M['UpdateResult'])
                    self.assertIn('模拟失败', app.last_update_result)
                    await pilot.press('escape')
                    app.query_one('#result-button').press()
                    await pilot.pause()
                    self.assertIsInstance(app.screen, M['UpdateResult'])
                    await pilot.press('escape')
                    self.assertEqual(str(progress.get_cell('1', 'stage')), '更新失败')
                    self.assertIn('模拟失败', str(progress.get_cell('1', 'detail')))
                    self.assertTrue(app.query_one('#table-box').display)
                    self.assertIn('成功 1 · 失败 1', str(app.query_one('#update-summary').content))
                finally:
                    finish_install.set()
                    for gate in gates:
                        gate.set()

    async def test_filter_select_clear_and_cancel_update(self):
        tools = []
        for i in range(49):
            t = M['Tool'](str(i), 'brew' if i < 32 else 'npm' if i < 42 else 'self', 'package-%02d' % i)
            t.local, t.latest = '1.0', '2.0' if i >= 46 else '1.0'
            if i == 0:
                t.local = "1.0, 0.9"
            tools.append(t)
        def collect(publish):
            for t in tools:
                publish(('tool', t))
            for group in M['GROUPS']:
                publish(('group_done', group))
        with patch.dict(G, collect=collect, run_update=lambda *a: self.fail('不应执行升级')):
            app = M['BumpApp']()
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                self.assertEqual(len(app.filtered_tools), 49)
                self.assertEqual(str(app.query_one(M["DataTable"]).get_row("0")[3]), "1.0, 0.9")
                self.assertFalse(app.selected)
                self.assertEqual(app.query_one(M['DataTable']).cursor_row, 0)
                await pilot.press('j')
                self.assertEqual(app.query_one(M['DataTable']).cursor_row, 1)
                await pilot.press('k')
                self.assertEqual(app.query_one(M['DataTable']).cursor_row, 0)
                await pilot.resize_terminal(90, 40)
                await pilot.pause()
                await pilot.press('l')
                await pilot.pause()
                self.assertGreater(app.query_one(M['DataTable']).scroll_x, 0)
                await pilot.press('h')
                await pilot.pause()
                self.assertEqual(app.query_one(M['DataTable']).scroll_x, 0)
                await pilot.resize_terminal(140, 40)
                await pilot.press('enter')
                self.assertNotIsInstance(app.screen, M['ConfirmUpdate'])
                await pilot.press('space')
                self.assertEqual(len(app.selected), 1)
                dark_bg = app.screen.styles.background
                await pilot.press('ctrl+t')
                await pilot.pause()
                self.assertEqual(app.theme, 'bump-light')
                self.assertEqual(M['BumpApp']().theme, 'bump-light')
                self.assertNotEqual(app.screen.styles.background, dark_bg)
                self.assertEqual(len(app.selected), 1)
                await pilot.press('enter')
                await pilot.pause()
                self.assertIsInstance(app.screen, M['ConfirmUpdate'])
                await pilot.press('escape')
                await pilot.pause()
                self.assertFalse(app.updating)
                app.query_one('#theme-toggle').press()
                await pilot.pause()
                self.assertEqual(app.theme, 'bump-terminal')
                self.assertTrue(app.native_ansi_color)
                self.assertEqual(M['load_theme_mode'](), 'terminal')
                self.assertEqual(M['BumpApp']().theme, 'bump-terminal')
                app.action_theme_toggle()
                await pilot.pause()
                self.assertEqual(app.theme, 'bump-dark')
                self.assertEqual(app.screen.styles.background, dark_bg)
                app.action_clear()
                app.query_one('#source').value = 'npm'
                await pilot.pause()
                self.assertEqual(len(app.filtered_tools), 10)
                app.query_one('#search').value = 'package-33'
                await pilot.pause()
                self.assertEqual([t.name for t in app.filtered_tools], ['package-33'])
                app.query_one('#search').focus()
                app.query_one('#search').value = ''
                await pilot.press('h', 'j', 'k', 'l')
                self.assertEqual(app.query_one('#search').value, 'hjkl')
                app.query_one('#search').value = 'no-match'
                await pilot.pause()
                self.assertEqual(len(app.filtered_tools), 0)
                app.action_refresh()
                await pilot.pause(0.2)
                self.assertEqual(len(app.tools), 49)
                await pilot.resize_terminal(90, 28)
                await pilot.pause()
                self.assertFalse(app.selected)


if __name__ == '__main__':
    unittest.main()

"""Check and fast-forward the Git checkout used by Aurum."""
import os
import shutil
import subprocess
from pathlib import Path


def find_git():
    git = shutil.which('git')
    if git:
        return git
    local = os.environ.get('LOCALAPPDATA')
    if local:
        desktop = Path(local)/'GitHubDesktop'
        versions = sorted(desktop.glob('app-*'), key=lambda path: path.stat().st_mtime, reverse=True)
        for folder in versions:
            for relative in ('cmd/git.exe', 'mingw64/bin/git.exe', 'bin/git.exe'):
                executable = folder/'resources'/'app'/'git'/relative
                if executable.is_file():
                    return str(executable)
    raise ValueError('Git was not found. Install Git for Windows, then restart Aurum.')


def update_code(root, pull=False):
    git = find_git()
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'}

    def run(*args, timeout=8, failure='Git could not read the checkout.'):
        try:
            result = subprocess.run([git, *args], cwd=root, env=env, text=True,
                                    errors='replace', capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError('Git timed out. Check your connection and try again.') from None
        if result.returncode:
            raise ValueError(failure)
        return result.stdout.strip()

    top = run('rev-parse', '--show-toplevel', failure='Start Aurum from the folder cloned in GitHub Desktop.')
    if Path(top).resolve() != root.resolve():
        raise ValueError('Start Aurum from the root of its GitHub Desktop clone.')
    branch = run('symbolic-ref', '--short', 'HEAD', failure='Check out a branch in GitHub Desktop first.')
    run('remote', 'get-url', 'origin', failure='This checkout has no origin remote. Check its repository settings in GitHub Desktop.')
    ref = 'refs/remotes/origin/'+branch
    old = run('rev-parse', 'HEAD')
    if pull and run('status', '--porcelain'):
        raise ValueError('The checkout has local changes. Review them in GitHub Desktop before pulling.')
    run('fetch', '--no-tags', 'origin', 'refs/heads/'+branch+':'+ref, timeout=45,
        failure='Could not fetch from GitHub. Check the network and access to the private repo. If Git needs a sign-in, run git fetch origin in a terminal on Windows and complete the GitHub prompt.')
    target = run('rev-parse', '--verify', ref)
    ahead, behind = map(int,run('rev-list', '--left-right', '--count', old+'...'+target).split())
    if ahead:
        message = f'{branch} has {ahead} local commit(s) and is {behind} commit(s) behind. Review the branch in GitHub Desktop.'
        if pull:
            raise ValueError(message)
        return {'message':message}
    if not behind:
        return {'message':f'{branch} is up to date ({old[:8]}).'}
    if not pull:
        return {'message':f'GitHub is reachable. {behind} update commit(s) available on {branch}.'}
    if (run('symbolic-ref','--short','HEAD')!=branch or run('rev-parse','HEAD')!=old
            or run('status','--porcelain')):
        raise ValueError('The branch or checkout changed while fetching. Review it in GitHub Desktop and retry.')
    run('merge', '--ff-only', target, timeout=20,
        failure='Git could not safely apply the update. Review the checkout in GitHub Desktop.')
    return {'message':f'Updated to {target[:8]}. Restart Aurum to load the new code.', 'from':old, 'to':target}

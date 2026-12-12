"""Explicitly select Protocol 1 recovery in self-owned pipe fixtures."""
from pathlib import Path
import subprocess


HISTORICAL_RECOVERY = '805939a93ffd4785060ee0df305ac764eb49fe09'


def checkout_revision(path):
    return subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()


def verify_fixture_pair(baseline, fixture_path):
    revision = checkout_revision(baseline)
    fixture_checkout = Path(fixture_path).resolve().parents[1]
    if revision != HISTORICAL_RECOVERY and revision != checkout_revision(fixture_checkout):
        raise ValueError('Recovery candidate source must match the fixture checkout')
    changed = subprocess.check_output(
        ['git', '-C', str(baseline), 'status', '--porcelain', '--untracked-files=no'], text=True)
    if changed:
        raise ValueError('Tracked recovery candidate files have changed')
    return revision


def select_owned_recovery(pipe, hello, *, historical=False):
    version = hello.get('transport_resume_version')
    epoch = hello.get('queue_epoch')
    assert type(version) is int and version == 1, hello
    assert type(epoch) is int and 1 <= epoch <= 2**53 - 1, hello
    if historical:
        assert 'transport_resume_select_version' not in hello, hello
        return None
    selection_version = hello.get('transport_resume_select_version')
    assert type(selection_version) is int and selection_version == 1, hello
    result = pipe.request('select_transport_resume', transport_resume_version=version, queue_epoch=epoch)
    confirmed_version = result.get('transport_resume_version')
    assert type(confirmed_version) is int and confirmed_version == version, result
    assert type(result.get('queue_epoch')) is int and result['queue_epoch'] == epoch, result
    return result

"""Standalone compute-node entry point shipped with one batch of launch tickets."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def atomic(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value))
    temp.replace(path)


def job_ids(root, batch, ticket):
    ids = []
    # The shipping side writes the remote layout into the batch: this script runs without Theta on its path.
    records = json.loads((batch / 'layout.json').read_text())['site_records']
    for path in (root / records).glob('*/submission.json'):
        try:
            data = json.loads(path.read_text())
            if (data.get('launch') or {}).get('id') == ticket and data.get('job_id'):
                ids.append(data['job_id'])
        except (OSError, ValueError):
            continue
    return ids


def enqueue(batch, command):
    receipt = batch / 'admission.json'
    result = subprocess.run(command, text=True, capture_output=True)
    match = re.fullmatch(r'(\d+)(?:;([\w.-]+))?', result.stdout.strip())
    if result.returncode:
        record = dict(state='failed', error=result.stderr.strip() or f'sbatch exited {result.returncode}')
    elif match:
        record = dict(state='accepted', submission_job_id=match[1], cluster=match[2])
    else:
        record = dict(state='unconfirmed', error='Unrecognized sbatch receipt: ' + result.stdout.strip())
    atomic(receipt, record)
    return record


def receipts(batch, tickets):
    admission_file = batch / 'admission.json'
    admission = json.loads(admission_file.read_text()) if admission_file.exists() else {}
    result = {}
    missing = []
    for ticket in tickets:
        path = batch / (ticket + '.json')
        if path.is_file():
            result[ticket] = {**admission, **json.loads(path.read_text())}
        else:
            missing.append(ticket)
            if admission:
                result[ticket] = admission
    if missing and admission.get('submission_job_id'):
        job = admission['submission_job_id']
        cluster = admission.get('cluster')
        args = ['sacct', '-nPX', '-j', job, '--format=JobIDRaw,State']
        if cluster:
            args.extend(['-M', cluster])
        try:
            accounting = subprocess.run(args, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return result
        terminal = {'COMPLETED', 'CANCELLED', 'FAILED', 'TIMEOUT', 'OUT_OF_MEMORY', 'NODE_FAIL',
                    'PREEMPTED', 'BOOT_FAIL', 'DEADLINE', 'REVOKED'}
        for line in accounting.stdout.splitlines():
            fields = line.split('|')
            if len(fields) < 2 or fields[0] != job or fields[1].split(' ')[0].rstrip('+') not in terminal:
                continue
            for ticket in missing:
                path = batch / (ticket + '.json')
                if path.is_file():
                    result[ticket] = {**admission, **json.loads(path.read_text())}
                else:
                    result[ticket] = {**admission, 'state': 'failed', 'job_ids': job_ids(Path.cwd(), batch, ticket),
                                      'error': f'Submission job {job} ended ({fields[1]}) before writing this receipt'}
            break
    return result


def submit(batch, python):
    from shutil import copyfile
    root = Path.cwd()
    objects = batch.parent / 'objects'
    for item in json.loads((batch / 'batch.json').read_text()):
        ticket = item['ticket']
        manifest = item['manifest']
        receipt = batch / (ticket + '.json')
        if receipt.exists():
            continue
        log = batch / (ticket + '.log')
        record = {'job_ids': []}
        try:
            with tempfile.TemporaryDirectory(dir=batch) as temp, log.open('w') as output:
                (batch / (ticket + '.started')).touch(exist_ok=False)
                stage = Path(temp)
                for relative, sha in {**manifest['files'], **item['inputs']}.items():
                    target = stage / relative
                    if not target.resolve().is_relative_to(stage.resolve()):
                        raise ValueError('Invalid staged path')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not re.fullmatch(r'[0-9a-f]{64}', sha):
                        raise ValueError('Invalid staged content hash')
                    try:
                        os.link(objects / sha, target)
                    except OSError:
                        copyfile(objects / sha, target)
                    if relative in item['inputs']:
                        with target.open('rb') as stream:
                            digest = hashlib.sha256()
                            for block in iter(lambda: stream.read(1048576), b''):
                                digest.update(block)
                            if digest.hexdigest() != sha:
                                raise ValueError('Staged input checksum mismatch')
                atomic(stage / '.thetaide/bundle.json', manifest)
                experiment = manifest['experiment']
                # A recipe's own interpreter is relative to the project root, which is the working directory.
                interpreter = experiment.get('python') or python
                subprocess.run([interpreter, str(stage / 'run_pipeline.py'), 'site', '_activate', '--root', str(root),
                                '--source', str(stage), '--bundle-sha256', manifest['bundle_sha256']],
                               stdout=output, stderr=subprocess.STDOUT, check=True)
                subprocess.run([interpreter, 'run_pipeline.py', experiment['selector'], *experiment['overrides']],
                               stdout=output, stderr=subprocess.STDOUT, check=True,
                               env={**os.environ, 'THETA_SUBMISSION_TICKET': ticket})
            record['state'] = 'submitted'
        except Exception as exc:
            detail = str(exc)
            if log.is_file() and isinstance(exc, subprocess.CalledProcessError):
                with log.open('rb') as stream:
                    stream.seek(max(0, log.stat().st_size - 2048))
                    detail += '\n' + stream.read().decode(errors='replace').strip()
            record.update(state='failed', error=detail)
        record['job_ids'] = job_ids(root, batch, ticket)
        record['remote_log'] = str(log)
        if record['state'] == 'submitted' and not record['job_ids']:
            record.update(state='failed', error='Pipeline exited without a confirmed training job ID')
        atomic(receipt, record)


if __name__ == '__main__':
    batch = Path(__file__).resolve().parent
    if sys.argv[1] == '--status':
        print(json.dumps(receipts(batch, sys.argv[2:])))
    elif sys.argv[1] == '--enqueue':
        print(json.dumps(enqueue(batch, sys.argv[2:])))
    else:
        submit(batch, sys.argv[1])

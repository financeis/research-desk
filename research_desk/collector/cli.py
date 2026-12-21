"""The ``collect`` command: ``python -m research_desk collect [options]``, and the
``pdfs audit | push | verify`` commands (``collector/archive.py``).

``register(subparsers)`` adds ``collect``; ``register_pdfs(subparsers)`` adds ``pdfs``.
Parsing sets ``args.func``; the entry point calls ``args.func(args)`` and exits with the
code it returns. ``archive`` is imported only when a ``pdfs`` command runs.

Exit codes (collector design §5.5):
  0 = complete success (no failures, possibly nothing to do)
  1 = total failure (config — missing values or a wrong remote PDF store setting — /
      auth / network / unhandled)
  2 = partial failure (some messages went to failed_attempts this run)
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import sys

from research_desk.collector.run import RunResult, run as run_collection
from research_desk.collector.settings import Config, load_config
from research_desk.collector.storage import build_storage
from research_desk.collector.telegram import TelegramClient, _get_original_filename, has_pdf
from research_desk.core.pdfstore import StorageConfigError
from research_desk.core.settings import MissingSetting

log = logging.getLogger(__name__)

DESCRIPTION = 'Collect PDF reports from a Telegram channel into Supabase + local FS.'


def register(subparsers) -> argparse.ArgumentParser:
    """Add the ``collect`` subcommand to ``subparsers`` (from ``add_subparsers()``).

    Returns the new parser. Its parsed namespace carries ``func=collect``.
    """
    p = subparsers.add_parser('collect', help=DESCRIPTION, description=DESCRIPTION)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        '--cutoff-days',
        type=int,
        default=None,
        help='Override INITIAL_CUTOFF_DAYS for this run (only effective on FIRST run when DB is empty).',
    )
    mode.add_argument(
        '--backfill-days',
        type=int,
        default=None,
        help='Backfill mode: fetch from N days ago, skip already-downloaded ones. '
             'Ignores last_seen state. For one-off historical collection.',
    )
    p.add_argument(
        '--dry-run',
        action='store_true',
        help='Show which messages would be downloaded without saving anything.',
    )
    p.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Set log level to DEBUG.',
    )
    p.set_defaults(func=collect)
    return p


DEFAULT_PUSH_CONCURRENCY = 8
MAX_PUSH_CONCURRENCY = 32   # below the S3 client's connection pool (core.pdfstore)
PDFS_DESCRIPTION = ('수집한 PDF를 원격 PDF 보관소(STORAGE_REMOTE=s3)로 옮기고 확인합니다. '
                    'stdout에 JSON 보고 하나, 진행은 stderr. 종료 코드 0 문제 없음 / 1 문제 있음·중단 / '
                    '4 준비 문제.')


def _at_least(minimum: int, maximum: int | None = None):
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f'정수가 아닙니다: {text!r}') from None
        if value < minimum or (maximum is not None and value > maximum):
            limits = f'{minimum}~{maximum}' if maximum is not None else f'{minimum} 이상'
            raise argparse.ArgumentTypeError(f'{limits}이어야 합니다: {value}')
        return value
    return parse


def register_pdfs(subparsers) -> argparse.ArgumentParser:
    """Add ``pdfs`` and its subcommands ``audit``, ``push``, ``verify``."""
    pdfs = subparsers.add_parser('pdfs', help='수집한 PDF 반출·확인: audit, push, verify',
                                 description=PDFS_DESCRIPTION)
    sub = pdfs.add_subparsers(dest='pdfs_command', required=True)
    audit = sub.add_parser(
        'audit', help='DB 행과 저장 폴더의 PDF를 맞춰 봅니다(원격 보관소 설정은 보지 않음)',
        description='reports 행마다 저장 폴더(STORAGE_BASE_DIR)에 PDF가 있는지, 크기가 같은지 봅니다.')
    audit.add_argument('--hash', action='store_true',
                       help='파일을 모두 읽어 SHA-256도 DB와 비교합니다(느림)')
    audit.set_defaults(func=pdfs_command)
    push = sub.add_parser(
        'push', help='저장 폴더의 PDF를 원격 보관소에 올립니다(없거나 다른 것만)',
        description='보관소에 없거나, 크기가 다르거나, ETag가 로컬 MD5와 다른 PDF만 올립니다. '
                    '올리기 전에 로컬 파일의 SHA-256이 DB와 같은지 확인합니다. 다시 돌려도 안전합니다.')
    push.add_argument('--dry-run', action='store_true', help='올리지 않고 올릴 것만 셉니다')
    push.add_argument('--limit', type=_at_least(1), default=None, metavar='N',
                      help='이번 실행에서 올리기를 시작할 파일 수 상한(시험용)')
    push.add_argument('--concurrency', type=_at_least(1, MAX_PUSH_CONCURRENCY),
                      default=DEFAULT_PUSH_CONCURRENCY, metavar='N',
                      help=f'동시에 올리는 수(기본 {DEFAULT_PUSH_CONCURRENCY}, 최대 {MAX_PUSH_CONCURRENCY})')
    push.set_defaults(func=pdfs_command)
    verify = sub.add_parser(
        'verify', help='DB 행과 원격 보관소를 맞춰 봅니다(있음·크기·ETag, 표본 내려받기)',
        description='reports 행마다 보관소에 PDF가 있는지, 크기가 같은지, 로컬 파일이 있으면 '
                    'ETag가 로컬 MD5와 같은지 봅니다.')
    verify.add_argument('--sample', type=_at_least(0), default=0, metavar='N',
                        help='무작위 N개와 이름이 까다로운 것·가장 큰 것을 내려받아 SHA-256을 DB와 비교합니다')
    verify.set_defaults(func=pdfs_command)
    return pdfs


def pdfs_command(args: argparse.Namespace) -> int:
    """Run ``pdfs <subcommand>`` (``collector/archive.py``); return the exit code."""
    from research_desk.collector import archive

    return archive.main(args)


def setup_logging(verbose: bool, level_str: str = 'INFO') -> None:
    level = logging.DEBUG if verbose else getattr(logging, level_str.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format='%(asctime)s %(levelname)-8s %(name)-10s %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        stream=sys.stderr,
    )


def compute_exit_code(result: RunResult) -> int:
    """Map a RunResult to an exit code per collector design §5.5."""
    if result.failed > 0 or result.retried_fail > 0:
        return 2
    return 0


async def _amain(args: argparse.Namespace, config: Config) -> int:
    async with TelegramClient(
        api_id=config.telegram_api_id,
        api_hash=config.telegram_api_hash,
        session_path=config.telegram_session_path,
    ) as client:
        storage = build_storage(
            supabase_url=config.supabase_url,
            supabase_service_key=config.supabase_service_key,
            base_dir=config.storage_base_dir,
        )
        if args.dry_run:
            return await _dry_run(client, storage, config, backfill_days=args.backfill_days)
        result = await run_collection(client, storage, config, backfill_days=args.backfill_days)
        return compute_exit_code(result)


async def _dry_run(client, storage, config, backfill_days: int | None = None) -> int:
    """List which messages would be processed, without writing anything.

    With backfill_days set, mirrors the real backfill-mode dedupe: fetch
    from N days ago and skip ids already in reports OR failed_attempts.
    Reports separate counts of "new" vs "already-known skipped" so the
    user can size disk and time before launching the real run
    (backfill design §1.3).

    Telegram fetch uses config.channel_ref(); storage lookups use the
    chat_username label (config.telegram_channel) so existing rows are
    deduped correctly.
    """
    channel_ref = config.channel_ref()
    chat_label = config.telegram_channel

    if backfill_days is not None:
        existing_ids = storage.get_all_message_ids(chat_label)
        existing_ids.update(storage.get_failed_message_ids(chat_label))
        log.info(
            "DRY RUN (backfill mode): %d existing message_ids will be skipped, "
            "fetching from %d days ago",
            len(existing_ids), backfill_days,
        )
        msgs = client.iter_messages_since_date(channel_ref, backfill_days)
    else:
        existing_ids = None
        last_seen = storage.get_max_seen_message_id(chat_label)
        if last_seen == 0:
            msgs = client.iter_messages_since_date(channel_ref, config.initial_cutoff_days)
        else:
            msgs = client.iter_messages_after_id(channel_ref, last_seen)

    log.info("DRY RUN — would process the following:")
    n = 0
    n_skipped_existing = 0
    async for msg in msgs:
        if not has_pdf(msg):
            continue
        if existing_ids is not None and msg.id in existing_ids:
            n_skipped_existing += 1
            continue
        log.info("  msg_id=%s sent_at=%s file=%s",
                 msg.id, msg.date.isoformat(), _get_original_filename(msg))
        n += 1

    log.info("DRY RUN — total %d new PDF messages", n)
    if existing_ids is not None:
        log.info("DRY RUN — also %d already-known messages skipped", n_skipped_existing)
    return 0


def collect(args: argparse.Namespace) -> int:
    """Run the collect command for the parsed ``args``; return the exit code."""
    try:
        config = load_config()
    except MissingSetting as e:
        print(f"Config error: Missing required env var: {e.name}", file=sys.stderr)
        return 1
    except StorageConfigError as e:   # "PDF 보관소 설정 오류: …" (names, never values)
        print(f"Config error: {e}", file=sys.stderr)
        return 1

    setup_logging(args.verbose, level_str=config.log_level)

    # Apply CLI overrides on top of env config
    if args.cutoff_days is not None:
        config = dataclasses.replace(config, initial_cutoff_days=args.cutoff_days)

    try:
        return asyncio.run(_amain(args, config))
    except KeyboardInterrupt:
        log.warning("Interrupted by user")
        return 1
    except Exception:
        log.exception("Fatal error")
        return 1

"""The voter takes its vote epoch from the Voter contract, never from epoch_boundaries.

Why it matters: epoch_boundaries is written only by the weekly post-mortem. On
2026-12-30 the post-mortem for the epoch that opened 2026-12-24 had not run, so the
voter picked 1797465600, an epoch that had already closed. It read last week's
bribes (an expected $29 instead of about $195), and the pre-boundary guard
aborted the backup vote. That night's boundary monitor would have aborted the same way,
because it runs the same voter.

The fake Voter models only what the read uses: the two epoch views and the block
they are read at.
"""

import pytest

from config.settings import VOTER_ADDRESS
from data.fetchers.fetch_live_snapshot import resolve_vote_epoch
from src.epoch_boundary import (
    InconsistentChainStateError,
    read_onchain_vote_epoch,
    read_voter_epoch_timestamp,
)

WEEK = 604800
STALE_TABLE_EPOCH = (
    1797465600  # 2026-12-17, the newest epoch_boundaries row on 2026-12-30
)
CHAIN_EPOCH = 1798070400  # 2026-12-24, what the Voter actually reported


class _View:
    def __init__(self, value=None, error=None, reads=None):
        self._value, self._error, self._reads = value, error, reads

    def __call__(self):
        return self

    def call(self, block_identifier="latest"):
        if self._reads is not None:
            self._reads.append(block_identifier)
        if self._error is not None:
            raise self._error
        return self._value


class _Functions:
    def __init__(self, **views):
        for name, view in views.items():
            setattr(self, name, view)


class _Contract:
    def __init__(self, **views):
        self.functions = _Functions(**views)


class _FakeW3:
    """``w3.eth.contract(address=..., abi=...)`` returns the given fake Voter."""

    def __init__(self, contract):
        self.contract_addresses = []
        w3 = self

        class _Eth:
            def contract(self, address, abi):
                w3.contract_addresses.append(address)
                return contract

        self.eth = _Eth()


def _voter_reporting(epoch, reads=None):
    return _Contract(_epochTimestamp=_View(value=epoch, reads=reads))


def test_resolve_vote_epoch_is_the_voter_contracts_epoch():
    # resolve_vote_epoch takes no database handle, so the table cannot reach it; this
    # checks it asks the configured Voter and returns what the Voter reports.
    w3 = _FakeW3(_voter_reporting(CHAIN_EPOCH))

    assert resolve_vote_epoch(w3) == CHAIN_EPOCH
    assert w3.contract_addresses == [VOTER_ADDRESS]


def test_resolve_vote_epoch_keeps_an_explicit_operator_override():
    w3 = _FakeW3(_voter_reporting(CHAIN_EPOCH))
    assert (
        resolve_vote_epoch(w3, forced_vote_epoch=STALE_TABLE_EPOCH) == STALE_TABLE_EPOCH
    )
    assert w3.contract_addresses == []  # an override never touches the chain


def test_read_is_made_at_the_requested_block():
    reads = []
    w3 = _FakeW3(_voter_reporting(CHAIN_EPOCH, reads=reads))
    assert (
        read_onchain_vote_epoch(w3, VOTER_ADDRESS, block_identifier=77279130)
        == CHAIN_EPOCH
    )
    assert reads == [77279130]


def test_falls_back_to_the_second_view_name_when_the_first_reverts():
    voter = _Contract(
        _epochTimestamp=_View(error=ValueError("execution reverted")),
        epochTimestamp=_View(value=CHAIN_EPOCH),
    )
    assert read_voter_epoch_timestamp(voter) == CHAIN_EPOCH


def test_a_failed_chain_read_raises_instead_of_returning_a_value():
    voter = _Contract(
        _epochTimestamp=_View(error=ConnectionError("RPC down")),
        epochTimestamp=_View(error=ConnectionError("RPC down")),
    )
    with pytest.raises(RuntimeError, match="Failed to read on-chain epoch timestamp"):
        read_voter_epoch_timestamp(voter)


def test_a_voter_without_either_view_raises():
    with pytest.raises(RuntimeError, match="missing"):
        read_voter_epoch_timestamp(_Contract())


@pytest.mark.parametrize("bad_value", [0, CHAIN_EPOCH + 1, CHAIN_EPOCH - WEEK // 2])
def test_a_value_that_is_not_a_thursday_epoch_raises(bad_value):
    with pytest.raises(InconsistentChainStateError):
        read_voter_epoch_timestamp(_voter_reporting(bad_value))

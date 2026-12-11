import pytest

from app.security.pii_vault import EphemeralPIIVault

TEXT = "Пишите на ivan.petrov@example.com или +375 (29) 123-45-67, карта 4111 1111 1111 1111."


def test_mask_removes_every_pattern() -> None:
    vault = EphemeralPIIVault()
    masked = vault.mask(TEXT)

    assert "ivan.petrov@example.com" not in masked
    assert "+375" not in masked
    assert "4111" not in masked
    assert "[EMAIL_1]" in masked
    assert "[PHONE_1]" in masked
    assert "[CARD_1]" in masked


def test_unmask_restores_original() -> None:
    vault = EphemeralPIIVault()

    assert vault.unmask_text(vault.mask(TEXT)) == TEXT


def test_same_value_gets_same_placeholder() -> None:
    vault = EphemeralPIIVault()
    masked = vault.mask("a@b.co и снова a@b.co")

    assert masked.count("[EMAIL_1]") == 2
    assert "[EMAIL_2]" not in masked


async def _chunks(*parts: str):
    for part in parts:
        yield part


async def test_stream_restores_split_placeholder() -> None:
    vault = EphemeralPIIVault()
    vault.mask("почта a@b.co внутри")

    output = "".join(
        [chunk async for chunk in vault.unmask_stream(_chunks("смс [EMA", "IL_1] конец"))]
    )

    assert output == "смс a@b.co конец"


async def test_stream_never_emits_raw_placeholder() -> None:
    vault = EphemeralPIIVault()
    vault.mask("почта a@b.co внутри")

    chunks = ["[", "EM", "AIL", "_1", "]"]
    output = "".join([chunk async for chunk in vault.unmask_stream(_chunks(*chunks))])

    assert output == "a@b.co"
    assert "[" not in output


@pytest.mark.parametrize("text", ["", "без персональных данных", "x@y.z"])
def test_mask_is_idempotent_for_clean_text(text: str) -> None:
    vault = EphemeralPIIVault()
    assert vault.unmask_text(vault.mask(text)) == text

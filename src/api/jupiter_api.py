import base64
import os
from dataclasses import dataclass
from typing import Any, Self

import dotenv
import httpx
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey


class JupiterAPIError(Exception): ...


@dataclass(frozen=True)
class Quote:
    input_mint: Pubkey
    output_mint: Pubkey
    in_amount: int
    out_amount: int

    @property
    def price(self) -> float:
        """Выходные единицы за одну входную (out / in)."""
        if self.in_amount <= 0:
            raise ValueError("in_amount должен быть > 0")
        return self.out_amount / self.in_amount


@dataclass(frozen=True)
class TransactionInstructions:
    input_mint: Pubkey
    output_mint: Pubkey
    in_amount: int
    out_amount: int
    other_amount_threshold: int
    slippage_bps: int
    price_impact_pct: float

    compute_budget_instructions: list[Instruction]
    setup_instructions: list[Instruction]
    swap_instruction: Instruction
    cleanup_instruction: Instruction | None
    other_instructions: list[Instruction]
    tip_instruction: Instruction | None

    address_lookup_tables: list[AddressLookupTableAccount]
    recent_blockhash: Hash
    last_valid_block_height: int

    @property
    def instructions(self) -> list[Instruction]:
        result = [
            *self.compute_budget_instructions,
            *self.setup_instructions,
            self.swap_instruction,
        ]
        if self.cleanup_instruction is not None:
            result.append(self.cleanup_instruction)
        result.extend(self.other_instructions)
        if self.tip_instruction is not None:
            result.append(self.tip_instruction)
        return result


class JupiterAPI:
    BASE_URL = "https://api.jup.ag/swap/v2"
    SOL_PUBKEY = "So11111111111111111111111111111111111111112"

    def __init__(self, api_key: str | None = None) -> None:
        dotenv.load_dotenv()
        api_key = api_key or os.getenv("JUPITER_API_KEY")
        headers = {"x-api-key": api_key} if api_key else {}
        self.client = httpx.Client(base_url=self.BASE_URL, headers=headers)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def get_quote(
            self,
            input_mint: str | Pubkey,
            output_mint: str | Pubkey,
            amount: int,
    ) -> Quote:
        """Лёгкая котировка через GET /order без taker (без transaction)."""
        params = {
            "inputMint": str(input_mint),
            "outputMint": str(output_mint),
            "amount": str(amount),
        }
        response = self.client.get("/order", params=params)
        data = self._parse_response(response, endpoint="/order")
        try:
            return Quote(
                input_mint=Pubkey.from_string(data["inputMint"]),
                output_mint=Pubkey.from_string(data["outputMint"]),
                in_amount=int(data["inAmount"]),
                out_amount=int(data["outAmount"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise JupiterAPIError(f"Неожиданный формат ответа /order: {exc!r}") from exc

    def get_transaction_instructions(
            self,
            output_mint: str | Pubkey,
            amount: int,
            taker: str | Pubkey,
            input_mint: str | Pubkey = SOL_PUBKEY,
            slippage_bps: int = 50,
            compute_unit_price_percentile: str | int | None = None,
            fast: bool = False,
    ) -> TransactionInstructions:
        params: dict[str, str] = {
            "inputMint": str(input_mint),
            "outputMint": str(output_mint),
            "amount": str(amount),
            "taker": str(taker),
            "slippageBps": str(slippage_bps),
        }
        if compute_unit_price_percentile is not None:
            params["computeUnitPricePercentile"] = str(compute_unit_price_percentile)
        if fast:
            params["mode"] = "fast"

        response = self.client.get("/build", params=params)
        data = self._parse_response(response, endpoint="/build")
        try:
            return self._to_transaction_params(data)
        except (KeyError, TypeError, ValueError) as exc:
            raise JupiterAPIError(f"Неожиданный формат ответа /build: {exc!r}") from exc

    @staticmethod
    def _parse_response(
            response: httpx.Response,
            endpoint: str = "/build",
    ) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None

        if response.is_error:
            detail = data.get("error") if isinstance(data, dict) else None
            raise JupiterAPIError(
                f"{endpoint} вернул {response.status_code}: {detail or response.text}"
            )
        if not isinstance(data, dict):
            raise JupiterAPIError(f"{endpoint} вернул не JSON-объект")
        return data

    @classmethod
    def _to_transaction_params(cls, data: dict[str, Any]) -> TransactionInstructions:
        cleanup = data.get("cleanupInstruction")
        tip = data.get("tipInstruction")
        blockhash = data["blockhashWithMetadata"]

        return TransactionInstructions(
            input_mint=Pubkey.from_string(data["inputMint"]),
            output_mint=Pubkey.from_string(data["outputMint"]),
            in_amount=int(data["inAmount"]),
            out_amount=int(data["outAmount"]),
            other_amount_threshold=int(data["otherAmountThreshold"]),
            slippage_bps=int(data["slippageBps"]),
            price_impact_pct=float(data["priceImpactPct"]),
            compute_budget_instructions=cls._instructions(
                data.get("computeBudgetInstructions")
            ),
            setup_instructions=cls._instructions(data.get("setupInstructions")),
            swap_instruction=cls._instruction(data["swapInstruction"]),
            cleanup_instruction=cls._instruction(cleanup) if cleanup else None,
            other_instructions=cls._instructions(data.get("otherInstructions")),
            tip_instruction=cls._instruction(tip) if tip else None,
            address_lookup_tables=[
                AddressLookupTableAccount(
                    Pubkey.from_string(key),
                    [Pubkey.from_string(address) for address in addresses],
                )
                for key, addresses in (
                        data.get("addressesByLookupTableAddress") or {}
                ).items()
            ],
            recent_blockhash=Hash.from_bytes(bytes(blockhash["blockhash"])),
            last_valid_block_height=int(blockhash["lastValidBlockHeight"]),
        )

    @classmethod
    def _instructions(cls, raw: list[dict[str, Any]] | None) -> list[Instruction]:
        return [cls._instruction(item) for item in raw or []]

    @staticmethod
    def _instruction(raw: dict[str, Any]) -> Instruction:
        return Instruction(
            Pubkey.from_string(raw["programId"]),
            base64.b64decode(raw["data"]),
            [
                AccountMeta(
                    Pubkey.from_string(account["pubkey"]),
                    is_signer=account["isSigner"],
                    is_writable=account["isWritable"],
                )
                for account in raw["accounts"]
            ],
        )

    def close(self) -> None:
        self.client.close()

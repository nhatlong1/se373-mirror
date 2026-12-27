"""Wrap ToolService as LangChain tools for the LLM.

Tools are rebuilt on EVERY chat turn by `build_tools(ctx, service)`: the workspace, conversation, turn number
and the customer's message are baked into the tool, so the LLM can only fill in business parameters, never the
workspace or "the customer has confirmed". A business that declares no group in /meta gets no tools for that
group (e.g. a gym that sells nothing -> no check_stock).
If the LLM fills in wrong parameters it gets status=invalid_args with the reason,
so it can fix them or ask the customer.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel

from business_api.contract import Endpoint
from observability.middleware import supports_kwarg
from schemas.ticket import TicketDraft
from tools.confirmation import TurnContext
from tools.descriptions import TICKET_DESCRIPTIONS, describe
from tools.result import ToolResult, validation_message
from tools.schemas import (
    TICKET_ARG_MODELS,
    CreateTicketArgs,
    GetTicketArgs,
    ListTicketsArgs,
    UpdateTicketArgs,
)
from tools.service import ToolService
from tools.ticket_service import TicketService, ticket_validation_message

logger = logging.getLogger(__name__)

# 9 tool của UC-03, theo thứ tự hiện cho LLM. create_request thuộc UC-07, chưa bật ở đây.
UC03_TOOLS = (
    Endpoint.GET_ORDER,
    Endpoint.CREATE_ORDER,
    Endpoint.GET_BOOKING,
    Endpoint.LIST_AVAILABLE_SLOTS,
    Endpoint.LIST_PRODUCTS,
    Endpoint.CHECK_STOCK,
    Endpoint.CREATE_BOOKING,
    Endpoint.RESCHEDULE_BOOKING,
    Endpoint.CANCEL_BOOKING,
)


def _tool(
    ctx: TurnContext,
    service: ToolService,
    endpoint: Endpoint,
    schema: type[BaseModel],
    *,
    callbacks: Any = None,
    config: RunnableConfig | Mapping[str, Any] | None = None,
) -> BaseTool:
    def run(**kwargs) -> dict:
        if config is not None and supports_kwarg(service.run, "config"):
            return service.run(ctx, endpoint, schema.model_validate(kwargs), callbacks=callbacks, config=config).dump()
        if callbacks is not None:
            return service.run(ctx, endpoint, schema.model_validate(kwargs), callbacks=callbacks).dump()
        return service.run(ctx, endpoint, schema.model_validate(kwargs)).dump()

    async def arun(**kwargs) -> dict:
        service_arun = getattr(service, "arun", None)
        if inspect.iscoroutinefunction(service_arun):
            validated = schema.model_validate(kwargs)
            if config is not None and supports_kwarg(service_arun, "config"):
                return (await service_arun(ctx, endpoint, validated, callbacks=callbacks, config=config)).dump()
            if callbacks is not None:
                return (await service_arun(ctx, endpoint, validated, callbacks=callbacks)).dump()
            return (await service_arun(ctx, endpoint, validated)).dump()
        return await asyncio.to_thread(run, **kwargs)

    return StructuredTool.from_function(
        func=run,
        coroutine=arun,
        name=str(endpoint),
        description=describe(endpoint, service.meta),
        args_schema=schema,
        handle_validation_error=validation_message,
    )


def build_tools(
    ctx: TurnContext,
    service: ToolService,
    *,
    callbacks: Any = None,
    config: RunnableConfig | Mapping[str, Any] | None = None,
) -> list[BaseTool]:
    tools = [
        _tool(ctx, service, endpoint, service.arg_models[endpoint], callbacks=callbacks, config=config)
        for endpoint in UC03_TOOLS
        if endpoint in service.arg_models
    ]
    logger.debug(
        "Built %d UC-03 LangChain tool(s) for workspace_id=%s conversation_id=%s",
        len(tools),
        ctx.workspace_id,
        ctx.conversation_id,
    )
    return tools


# ---------------------------------------------------------------------------------- UC-04 tickets
# Built per turn like the UC-03 tools: workspace and actor (always the agent) are bound by code, so
# the LLM only fills business arguments. list_tickets filters by customer phone, which covers
# de_tai_03's list_tickets_by_customer.
TICKET_TOOLS = ("create_ticket", "get_ticket", "list_tickets", "update_ticket")


def build_ticket_tools(ctx: TurnContext, tickets: TicketService) -> list[BaseTool]:
    def create(args: CreateTicketArgs) -> ToolResult:
        draft = TicketDraft.model_validate(args.model_dump(exclude={"phone", "customer_name", "customer_email"}))
        return tickets.create_ticket(
            ctx,
            args.phone,
            draft,
            customer_name=args.customer_name,
            customer_email=args.customer_email,
        )

    def get(args: GetTicketArgs) -> ToolResult:
        return tickets.get_ticket(ctx, args.ticket_id, args.phone)

    def list_(args: ListTicketsArgs) -> ToolResult:
        return tickets.list_tickets(ctx, args.phone, args.status, args.related_order_or_booking)

    def update(args: UpdateTicketArgs) -> ToolResult:
        return tickets.update_ticket(
            ctx,
            args.ticket_id,
            args.phone,
            args.note,
            args.status,
            customer_name=args.customer_name,
            customer_email=args.customer_email,
        )

    handlers = {
        "create_ticket": create,
        "get_ticket": get,
        "list_tickets": list_,
        "update_ticket": update,
    }
    return [_ticket_tool(name, TICKET_ARG_MODELS[name], handlers[name]) for name in TICKET_TOOLS]


def _ticket_tool(name: str, schema: type[BaseModel], handler) -> BaseTool:
    def run(**kwargs) -> dict:
        return handler(schema.model_validate(kwargs)).dump()

    async def arun(**kwargs) -> dict:
        # TicketStore uses blocking SQLite; offload to a worker thread so the event loop never stalls.
        return await asyncio.to_thread(run, **kwargs)

    return StructuredTool.from_function(
        func=run,
        coroutine=arun,
        name=name,
        description=TICKET_DESCRIPTIONS[name],
        args_schema=schema,
        handle_validation_error=ticket_validation_message,
    )

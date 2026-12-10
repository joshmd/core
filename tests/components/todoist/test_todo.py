"""Unit tests for the Todoist todo platform."""

from datetime import date, datetime
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant.typing import WebSocketGenerator
from todoist_api_python.models import Section, Task

from homeassistant.components.todo import (
    DOMAIN as TODO_DOMAIN,
    TodoServiceArgument,
    TodoServices,
)
from homeassistant.components.todoist.const import DOMAIN
from homeassistant.components.todoist.services import (
    TodoistService,
    TodoistServiceArgument,
)
from homeassistant.const import Platform, TargetKey
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_component import async_update_entity

from .conftest import (
    PROJECT_ID,
    SECTION_ID,
    make_api_due,
    make_api_response,
    make_api_task,
)


@pytest.fixture(autouse=True)
def platforms() -> list[Platform]:
    """Fixture to specify platforms to test."""
    return [Platform.TODO]


@pytest.fixture(autouse=True)
async def set_time_zone(hass: HomeAssistant) -> None:
    """Set the time zone for the tests that keesp UTC-6 all year round."""
    await hass.config.async_set_time_zone("America/Regina")


@pytest.mark.parametrize(
    ("tasks", "expected_state"),
    [
        ([], "0"),
        ([make_api_task(id="12345", content="Soda", completed_at=None)], "1"),
        (
            [
                make_api_task(
                    id="12345", content="Soda", completed_at="2021-10-01T00:00:00"
                )
            ],
            "0",
        ),
        (
            [
                make_api_task(id="12345", content="Milk", completed_at=None),
                make_api_task(id="54321", content="Soda", completed_at=None),
            ],
            "2",
        ),
        (
            [
                make_api_task(
                    id="12345",
                    content="Soda",
                    completed_at=None,
                    project_id="other-project-id",
                )
            ],
            "0",
        ),
        (
            [
                make_api_task(
                    id="12345", content="sub-task", completed_at=None, parent_id="1"
                )
            ],
            "0",
        ),
    ],
)
async def test_todo_item_state(
    hass: HomeAssistant,
    setup_integration: None,
    expected_state: str,
) -> None:
    """Test for a To-do List entity state."""

    state = hass.states.get("todo.name")
    assert state
    assert state.state == expected_state


@pytest.mark.parametrize(
    ("tasks", "item_data", "tasks_after_update", "add_kwargs", "expected_item"),
    [
        (
            [],
            {},
            [make_api_task(id="task-id-1", content="Soda", completed_at=None)],
            {"content": "Soda", "due_string": "no date", "description": ""},
            {"uid": "task-id-1", "summary": "Soda", "status": "needs_action"},
        ),
        (
            [],
            {TodoServiceArgument.DUE_DATE: "2023-11-18"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    due=make_api_due(
                        date="2023-11-18", is_recurring=False, string="today"
                    ),
                )
            ],
            {"description": "", "due_date": date(2023, 11, 18)},
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "due": "2023-11-18",
            },
        ),
        (
            [],
            {TodoServiceArgument.DUE_DATETIME: "2023-11-18T06:30:00"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    due=make_api_due(
                        date="2023-11-18T12:30:00.000000Z",
                        is_recurring=False,
                        string="today",
                    ),
                )
            ],
            {
                "description": "",
                "due_datetime": datetime(
                    2023, 11, 18, 6, 30, tzinfo=ZoneInfo("US/Central")
                ),
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "due": "2023-11-18T06:30:00-06:00",
            },
        ),
        (
            [],
            {TodoServiceArgument.DESCRIPTION: "6-pack"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    description="6-pack",
                    completed_at=None,
                )
            ],
            {"description": "6-pack", "due_string": "no date"},
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "description": "6-pack",
            },
        ),
    ],
    ids=["summary", "due_date", "due_datetime", "description"],
)
async def test_add_todo_list_item(
    hass: HomeAssistant,
    setup_integration: None,
    api: AsyncMock,
    item_data: dict[str, Any],
    tasks_after_update: list[Task],
    add_kwargs: dict[str, Any],
    expected_item: dict[str, Any],
) -> None:
    """Test for adding a To-do Item."""

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "0"

    api.add_task = AsyncMock()
    # Fake API response when state is refreshed after create
    api.get_tasks.side_effect = make_api_response(tasks_after_update)

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {TodoServiceArgument.ITEM: "Soda", **item_data},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    args = api.add_task.call_args
    assert args
    assert args.kwargs == {"project_id": PROJECT_ID, "content": "Soda", **add_kwargs}

    # Verify state is refreshed
    state = hass.states.get("todo.name")
    assert state
    assert state.state == "1"

    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        {},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
        return_response=True,
    )
    assert result == {"todo.name": {"items": [expected_item]}}


@pytest.mark.parametrize("tasks", [[]])
@pytest.mark.usefixtures("setup_integration")
async def test_new_task_action_refreshes_todo_list(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test the To-do list reflects a task created by the new_task action."""
    state = hass.states.get("todo.name")
    assert state
    assert state.state == "0"

    # Fake API response when state is refreshed after create
    api.get_tasks.side_effect = make_api_response(
        [make_api_task(id="task-id-1", content="Soda", completed_at=None)]
    )

    await hass.services.async_call(
        DOMAIN,
        TodoistService.NEW_TASK,
        {
            TodoistServiceArgument.CONTENT: "Soda",
            TodoistServiceArgument.PROJECT: "Name",
        },
        blocking=True,
    )

    api.add_task.assert_called_once_with("Soda", project_id=PROJECT_ID)

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "1"


@pytest.mark.parametrize(
    ("tasks"), [[make_api_task(id="task-id-1", content="Soda", completed_at=None)]]
)
async def test_update_todo_item_status(
    hass: HomeAssistant,
    setup_integration: None,
    api: AsyncMock,
) -> None:
    """Test for updating a To-do Item that changes the status."""

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "1"

    api.complete_task = AsyncMock()
    api.uncomplete_task = AsyncMock()

    # Fake API response when state is refreshed after complete
    api.get_tasks.side_effect = make_api_response(
        [
            make_api_task(
                id="task-id-1", content="Soda", completed_at="2021-10-01T00:00:00"
            )
        ]
    )

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {
            TodoServiceArgument.ITEM: "task-id-1",
            TodoServiceArgument.STATUS: "completed",
        },
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )
    assert api.complete_task.called
    args = api.complete_task.call_args
    assert args
    assert args.kwargs.get("task_id") == "task-id-1"
    assert not api.uncomplete_task.called

    # Verify state is refreshed
    state = hass.states.get("todo.name")
    assert state
    assert state.state == "0"

    # Fake API response when state is refreshed after reopening task
    api.get_tasks.side_effect = make_api_response(
        [make_api_task(id="task-id-1", content="Soda", completed_at=None)]
    )

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {
            TodoServiceArgument.ITEM: "task-id-1",
            TodoServiceArgument.STATUS: "needs_action",
        },
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )
    assert api.uncomplete_task.called
    args = api.uncomplete_task.call_args
    assert args
    assert args.kwargs.get("task_id") == "task-id-1"

    # Verify state is refreshed
    state = hass.states.get("todo.name")
    assert state
    assert state.state == "1"


@pytest.mark.parametrize(
    ("tasks", "update_data", "tasks_after_update", "update_kwargs", "expected_item"),
    [
        (
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    description="desc",
                )
            ],
            {TodoServiceArgument.RENAME: "Milk"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Milk",
                    completed_at=None,
                    description="desc",
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Milk",
                "description": "desc",
                "due_string": "no date",
            },
            {
                "uid": "task-id-1",
                "summary": "Milk",
                "status": "needs_action",
                "description": "desc",
            },
        ),
        (
            [make_api_task(id="task-id-1", content="Soda", completed_at=None)],
            {TodoServiceArgument.DUE_DATE: "2023-11-18"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    due=make_api_due(
                        date="2023-11-18", is_recurring=False, string="today"
                    ),
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Soda",
                "due_date": date(2023, 11, 18),
                "description": "",
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "due": "2023-11-18",
            },
        ),
        (
            [make_api_task(id="task-id-1", content="Soda", completed_at=None)],
            {TodoServiceArgument.DUE_DATETIME: "2023-11-18T06:30:00"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    due=make_api_due(
                        date="2023-11-18T12:30:00.000000Z",
                        is_recurring=False,
                        string="today",
                    ),
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Soda",
                "due_datetime": datetime(
                    2023, 11, 18, 6, 30, tzinfo=ZoneInfo("US/Central")
                ),
                "description": "",
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "due": "2023-11-18T06:30:00-06:00",
            },
        ),
        (
            [make_api_task(id="task-id-1", content="Soda", completed_at=None)],
            {TodoServiceArgument.DESCRIPTION: "6-pack"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    description="6-pack",
                    completed_at=None,
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Soda",
                "description": "6-pack",
                "due_string": "no date",
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "description": "6-pack",
            },
        ),
        (
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    description="6-pack",
                    completed_at=None,
                )
            ],
            {TodoServiceArgument.DESCRIPTION: None},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    completed_at=None,
                    description="",
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Soda",
                "description": "",
                "due_string": "no date",
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
            },
        ),
        (
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    description="6-pack",
                    completed_at=None,
                    # Create a mock task with a Due object and verify the due string
                    # gets preserved when verifying the kwargs to update below
                    due=make_api_due(
                        date="2024-01-01", is_recurring=True, string="every day"
                    ),
                )
            ],
            {TodoServiceArgument.DUE_DATE: "2024-02-01"},
            [
                make_api_task(
                    id="task-id-1",
                    content="Soda",
                    description="6-pack",
                    completed_at=None,
                    due=make_api_due(
                        date="2024-02-01", is_recurring=True, string="every day"
                    ),
                )
            ],
            {
                "task_id": "task-id-1",
                "content": "Soda",
                "description": "6-pack",
                "due_date": date(2024, 2, 1),
                "due_string": "every day",
            },
            {
                "uid": "task-id-1",
                "summary": "Soda",
                "status": "needs_action",
                "description": "6-pack",
                "due": "2024-02-01",
            },
        ),
    ],
    ids=[
        "rename",
        "due_date",
        "due_datetime",
        "description",
        "clear_description",
        "due_date_with_recurrence",
    ],
)
async def test_update_todo_items(
    hass: HomeAssistant,
    setup_integration: None,
    api: AsyncMock,
    update_data: dict[str, Any],
    tasks_after_update: list[Task],
    update_kwargs: dict[str, Any],
    expected_item: dict[str, Any],
) -> None:
    """Test for updating a To-do Item that changes the summary."""

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "1"

    api.update_task = AsyncMock()

    # Fake API response when state is refreshed after close
    api.get_tasks.side_effect = make_api_response(tasks_after_update)

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {TodoServiceArgument.ITEM: "task-id-1", **update_data},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )
    assert api.update_task.called
    args = api.update_task.call_args
    assert args
    assert args.kwargs == update_kwargs

    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        {},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
        return_response=True,
    )
    assert result == {"todo.name": {"items": [expected_item]}}


@pytest.mark.parametrize(
    ("tasks"),
    [
        [
            make_api_task(id="task-id-1", content="Soda", completed_at=None),
            make_api_task(id="task-id-2", content="Milk", completed_at=None),
        ]
    ],
)
async def test_remove_todo_item(
    hass: HomeAssistant,
    setup_integration: None,
    api: AsyncMock,
) -> None:
    """Test for removing a To-do Item."""

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "2"

    api.delete_task = AsyncMock()
    # Fake API response when state is refreshed after close
    api.get_tasks.side_effect = make_api_response([])

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.REMOVE_ITEM,
        {TodoServiceArgument.ITEM: ["task-id-1", "task-id-2"]},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )
    assert api.delete_task.call_count == 2
    args = api.delete_task.call_args_list
    assert args[0].kwargs.get("task_id") == "task-id-1"
    assert args[1].kwargs.get("task_id") == "task-id-2"

    await async_update_entity(hass, "todo.name")
    state = hass.states.get("todo.name")
    assert state
    assert state.state == "0"


@pytest.mark.parametrize(
    ("tasks"), [[make_api_task(id="task-id-1", content="Cheese", completed_at=None)]]
)
async def test_subscribe(
    hass: HomeAssistant,
    setup_integration: None,
    api: AsyncMock,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test for subscribing to state updates."""

    # Subscribe and get the initial list
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "todo/item/subscribe",
            "entity_id": "todo.name",
        }
    )
    msg = await client.receive_json()
    assert msg["success"]
    assert msg["result"] is None
    subscription_id = msg["id"]

    msg = await client.receive_json()
    assert msg["id"] == subscription_id
    assert msg["type"] == "event"
    items = msg["event"].get("items")
    assert items
    assert len(items) == 1
    assert items[0]["summary"] == "Cheese"
    assert items[0]["status"] == "needs_action"
    assert items[0]["uid"]

    # Fake API response when state is refreshed
    api.get_tasks.side_effect = make_api_response(
        [make_api_task(id="test-id-1", content="Wine", completed_at=None)]
    )
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {TodoServiceArgument.ITEM: "Cheese", TodoServiceArgument.RENAME: "Wine"},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    # Verify update is published
    msg = await client.receive_json()
    assert msg["id"] == subscription_id
    assert msg["type"] == "event"
    items = msg["event"].get("items")
    assert items
    assert len(items) == 1
    assert items[0]["summary"] == "Wine"
    assert items[0]["status"] == "needs_action"
    assert items[0]["uid"]


@pytest.mark.parametrize(
    "tasks",
    [
        [
            make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID),
            make_api_task(id="task-id-2", content="Milk"),
            make_api_task(id="task-id-3", content="Eggs", section_id="unknown-id"),
        ]
    ],
)
@pytest.mark.usefixtures("setup_integration")
async def test_todo_item_category(hass: HomeAssistant) -> None:
    """Test a task's section is its category."""
    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        {},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
        return_response=True,
    )
    assert result == {
        "todo.name": {
            "items": [
                {
                    "uid": "task-id-1",
                    "summary": "Bread",
                    "status": "needs_action",
                    "category": "Section Name",
                },
                {"uid": "task-id-2", "summary": "Milk", "status": "needs_action"},
                {"uid": "task-id-3", "summary": "Eggs", "status": "needs_action"},
            ]
        }
    }


@pytest.mark.parametrize("tasks", [[]])
@pytest.mark.usefixtures("setup_integration")
async def test_add_todo_item_category(hass: HomeAssistant, api: AsyncMock) -> None:
    """Test adding a task to a section, matched without case."""
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {
            TodoServiceArgument.ITEM: "Bread",
            TodoServiceArgument.CATEGORY: "section name",
        },
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    api.add_task.assert_called_once_with(
        content="Bread",
        description="",
        due_string="no date",
        project_id=PROJECT_ID,
        section_id=SECTION_ID,
    )


@pytest.mark.parametrize("tasks", [[]])
@pytest.mark.usefixtures("setup_integration")
async def test_add_todo_item_unknown_category(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test a category that isn't a section is refused, not created."""
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            TODO_DOMAIN,
            TodoServices.ADD_ITEM,
            {TodoServiceArgument.ITEM: "Bread", TodoServiceArgument.CATEGORY: "Bakery"},
            target={TargetKey.ENTITY_ID: "todo.name"},
            blocking=True,
        )

    assert exc_info.value.translation_key == "category_invalid"
    assert exc_info.value.translation_placeholders == {
        "project": "Name",
        "category": "Bakery",
        "sections": "Section Name",
    }
    api.add_task.assert_not_called()
    api.add_section.assert_not_called()


@pytest.mark.parametrize(
    ("tasks", "update_data", "move_kwargs"),
    [
        (
            [make_api_task(id="task-id-1", content="Bread")],
            {TodoServiceArgument.CATEGORY: "Section Name"},
            {"section_id": SECTION_ID},
        ),
        (
            [make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID)],
            {TodoServiceArgument.CATEGORY: ""},
            {"project_id": PROJECT_ID},
        ),
        (
            [make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID)],
            {TodoServiceArgument.CATEGORY: None},
            {"project_id": PROJECT_ID},
        ),
    ],
    ids=["set", "clear_empty", "clear_none"],
)
@pytest.mark.usefixtures("setup_integration")
async def test_update_todo_item_category(
    hass: HomeAssistant,
    api: AsyncMock,
    update_data: dict[str, Any],
    move_kwargs: dict[str, str],
) -> None:
    """Test changing a task's category moves it to that section."""
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {TodoServiceArgument.ITEM: "task-id-1", **update_data},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    api.move_task.assert_called_once_with(task_id="task-id-1", **move_kwargs)


@pytest.mark.parametrize(
    "tasks",
    [[make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID)]],
)
@pytest.mark.parametrize(
    "update_data",
    [
        {TodoServiceArgument.STATUS: "completed"},
        {TodoServiceArgument.RENAME: "Rolls"},
        {TodoServiceArgument.CATEGORY: "SECTION NAME"},
    ],
    ids=["status", "rename", "same_category"],
)
@pytest.mark.usefixtures("setup_integration")
async def test_update_todo_item_keeps_section(
    hass: HomeAssistant, api: AsyncMock, update_data: dict[str, Any]
) -> None:
    """Test an update that leaves the category alone doesn't move the task.

    Todoist moves a task to the end of its section, so a needless move would
    reorder it.
    """
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {TodoServiceArgument.ITEM: "task-id-1", **update_data},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    api.move_task.assert_not_called()


@pytest.mark.parametrize("tasks", [[make_api_task(id="task-id-1", content="Bread")]])
@pytest.mark.usefixtures("setup_integration")
async def test_update_todo_item_unknown_category(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test an unknown category is refused before anything changes."""
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            TODO_DOMAIN,
            TodoServices.UPDATE_ITEM,
            {
                TodoServiceArgument.ITEM: "task-id-1",
                TodoServiceArgument.RENAME: "Rolls",
                TodoServiceArgument.CATEGORY: "Bakery",
            },
            target={TargetKey.ENTITY_ID: "todo.name"},
            blocking=True,
        )

    assert exc_info.value.translation_key == "category_invalid"
    api.update_task.assert_not_called()
    api.move_task.assert_not_called()


@pytest.mark.parametrize("tasks", [[make_api_task(id="task-id-1", content="Bread")]])
@pytest.mark.usefixtures("setup_integration")
async def test_update_todo_item_category_without_sections(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test setting a category in a project that has no sections."""
    api.get_sections.side_effect = make_api_response([])
    await async_update_entity(hass, "todo.name")

    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            TODO_DOMAIN,
            TodoServices.UPDATE_ITEM,
            {
                TodoServiceArgument.ITEM: "task-id-1",
                TodoServiceArgument.CATEGORY: "Bakery",
            },
            target={TargetKey.ENTITY_ID: "todo.name"},
            blocking=True,
        )

    assert exc_info.value.translation_key == "section_invalid"
    assert exc_info.value.translation_placeholders == {
        "project": "Name",
        "section": "Bakery",
    }
    api.move_task.assert_not_called()


@pytest.mark.parametrize("tasks", [[]])
@pytest.mark.usefixtures("setup_integration")
async def test_add_todo_item_duplicate_section_names(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test a category naming two sections uses the first in Todoist's order."""
    api.get_sections.side_effect = make_api_response(
        [
            Section(
                id="later-bakery",
                project_id=PROJECT_ID,
                name="Bakery",
                order=3,
                is_collapsed=False,
            ),
            Section(
                id="first-bakery",
                project_id=PROJECT_ID,
                name="Bakery",
                order=2,
                is_collapsed=False,
            ),
        ]
    )
    await async_update_entity(hass, "todo.name")

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {TodoServiceArgument.ITEM: "Bread", TodoServiceArgument.CATEGORY: "Bakery"},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
    )

    assert api.add_task.call_args.kwargs["section_id"] == "first-bakery"


@pytest.mark.parametrize(
    "tasks",
    [[make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID)]],
)
@pytest.mark.usefixtures("setup_integration")
async def test_section_fetch_failure_keeps_sections(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test a failed section fetch keeps the list available with its categories."""
    api.get_sections.side_effect = Exception("Todoist is down")
    api.get_tasks.side_effect = make_api_response(
        [
            make_api_task(id="task-id-1", content="Bread", section_id=SECTION_ID),
            make_api_task(id="task-id-2", content="Milk"),
        ]
    )
    await async_update_entity(hass, "todo.name")

    state = hass.states.get("todo.name")
    assert state
    assert state.state == "2"
    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        {},
        target={TargetKey.ENTITY_ID: "todo.name"},
        blocking=True,
        return_response=True,
    )
    assert result["todo.name"]["items"][0]["category"] == "Section Name"


@pytest.mark.parametrize(
    "tasks",
    [
        [
            make_api_task(id="parent-id", content="Bake", section_id=SECTION_ID),
            make_api_task(id="child-id", content="Buy flour", parent_id="parent-id"),
        ]
    ],
)
@pytest.mark.usefixtures("setup_integration")
async def test_subtask_category_cannot_change(
    hass: HomeAssistant, api: AsyncMock
) -> None:
    """Test a subtask can't be moved, which would detach it from its parent.

    The list leaves subtasks out, so an update can't find one.
    """
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            TODO_DOMAIN,
            TodoServices.UPDATE_ITEM,
            {TodoServiceArgument.ITEM: "child-id", TodoServiceArgument.CATEGORY: ""},
            target={TargetKey.ENTITY_ID: "todo.name"},
            blocking=True,
        )

    assert exc_info.value.translation_key == "item_not_found"
    api.move_task.assert_not_called()

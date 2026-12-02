"""Unit tests for UiTreePruner filtering, depth cap, node cap, and time budget."""

from dataclasses import dataclass, field
import time

from vibes.windows_control.context_inspector import UiTreePruner


@dataclass
class FakeRect:
    left: int
    top: int
    right: int
    bottom: int


@dataclass
class FakeControl:
    ControlTypeName: str
    Name: str
    HasKeyboardFocus: bool = False
    IsOffscreen: bool = False
    BoundingRectangle: FakeRect = field(default_factory=lambda: FakeRect(0, 0, 100, 30))
    children: list["FakeControl"] = field(default_factory=list)
    delay_sec: float = 0.0

    def GetChildren(self):
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        return self.children


def test_pruner_filters_only_actionable_controls():
    root = FakeControl(
        ControlTypeName="WindowControl",
        Name="Main",
        children=[
            FakeControl(ControlTypeName="PaneControl", Name="Container", children=[
                FakeControl(ControlTypeName="TextControl", Name="Static Label"),
                FakeControl(ControlTypeName="ButtonControl", Name="Submit"),
                FakeControl(ControlTypeName="ButtonControl", Name="Hidden", IsOffscreen=True),
                FakeControl(ControlTypeName="EditControl", Name="Message Box", HasKeyboardFocus=True),
            ])
        ],
    )
    pruner = UiTreePruner(max_depth=8, max_nodes=60, time_budget_ms=150.0)
    nodes = pruner.prune(root)
    assert len(nodes) == 2
    assert nodes[0].id == 0 and nodes[0].type == "Button" and nodes[0].name == "Submit"
    assert nodes[1].id == 1 and nodes[1].type == "Edit" and nodes[1].focused is True


def test_pruner_respects_max_nodes_and_max_depth():
    # Deep chain beyond depth 8
    leaf = FakeControl(ControlTypeName="ButtonControl", Name="TooDeep")
    cur = leaf
    for _ in range(10):
        cur = FakeControl(ControlTypeName="PaneControl", Name="P", children=[cur])

    # Wide siblings exceeding max_nodes=10
    wide = [FakeControl(ControlTypeName="ButtonControl", Name=f"Btn {i}") for i in range(25)]
    root = FakeControl(ControlTypeName="WindowControl", Name="Root", children=[cur] + wide)

    pruner = UiTreePruner(max_depth=8, max_nodes=10, time_budget_ms=150.0)
    nodes = pruner.prune(root)
    assert len(nodes) == 10
    assert all(n.name != "TooDeep" for n in nodes)


def test_pruner_respects_time_budget():
    slow_children = [
        FakeControl(ControlTypeName="ButtonControl", Name=f"Slow {i}", delay_sec=0.04)
        for i in range(20)
    ]
    root = FakeControl(ControlTypeName="WindowControl", Name="Root", children=slow_children)
    pruner = UiTreePruner(max_depth=8, max_nodes=60, time_budget_ms=50.0)
    t0 = time.perf_counter()
    nodes = pruner.prune(root)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 150.0
    assert len(nodes) < 20


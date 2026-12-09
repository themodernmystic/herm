import unittest
from herm_workflows.agent import select_local


class RouterTests(unittest.TestCase):
    def test_local_router_only_returns_catalogue_choices(self):
        calls = []

        def request(route, body):
            calls.append(route)
            if route == "show":
                return {"details": {"format": "gguf"}}
            return {"message": {"content": '{"workflow":"stock"}'}}

        self.assertEqual(
            select_local("example", "inventory", [{"id": "stock"}], request), "stock"
        )
        self.assertEqual(calls, ["show", "chat"])

    def test_cloud_route_stops_before_task_is_sent(self):
        calls = []

        def request(route, body):
            calls.append((route, body))
            return {"remote_model": "external", "details": {"format": "gguf"}}

        with self.assertRaisesRegex(ValueError, "installed local"):
            select_local("remote", "private task", [{"id": "delivery"}], request)
        self.assertEqual(calls, [("show", {"model": "remote", "verbose": False})])

    def test_invalid_model_output_is_rejected(self):
        def request(route, body):
            return (
                {"details": {"format": "gguf"}}
                if route == "show"
                else {"message": {"content": '{"workflow":"other"}'}}
            )

        with self.assertRaisesRegex(ValueError, "outside"):
            select_local("example", "task", [{"id": "stock"}], request)

import unittest

from template_preview import ROOT, expand


KEY_PARAMETER = "backendAzureStorageAccountContainerKeyName"


def init_keys(value):
    if isinstance(value, dict):
        if (value.get("displayName") == "Terraform Init"
                and "BACKEND_AZURE_STORAGE_ACCOUNT_CONTAINER_KEY_NAME" in value.get("env", {})):
            yield value["env"]["BACKEND_AZURE_STORAGE_ACCOUNT_CONTAINER_KEY_NAME"]
        for child in value.values():
            yield from init_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from init_keys(child)


class BackendKeyTests(unittest.TestCase):
    def test_entries_preserve_defaults_and_forward_exact_keys(self):
        for entry, count in (("cd-template.yaml", 2), ("ci-template.yaml", 1)):
            for workspace in ("dev", "default", "production"):
                for key in (None, "", "alz-devops-runners/terraform.tfstate",
                            "nested/team/runner state.tfstate"):
                    with self.subTest(entry=entry, workspace=workspace, key=key):
                        specs = {"terraformWorkspace": workspace}
                        if key is not None:
                            specs[KEY_PARAMETER] = key
                        rendered = expand(ROOT / ".pipelines" / entry, {
                            "projects": [{"name": "infra", "projectType": "terraform",
                                          "projectSpecs": specs}],
                        })
                        self.assertEqual(list(init_keys(rendered)),
                                         [key or f"{workspace}/terraform.tfstate"] * count)

    def test_direct_helpers_accept_override(self):
        helpers = ROOT / ".pipelines" / "helpers" / "terraform"
        for filename, inputs, count in (
            ("terraform.yaml", {}, 2),
            ("terraform-ci.yaml", {"name": "infra"}, 1),
        ):
            with self.subTest(filename=filename):
                rendered = expand(helpers / filename, {
                    **inputs, KEY_PARAMETER: "nested/terraform.tfstate",
                })
                self.assertEqual(list(init_keys(rendered)),
                                 ["nested/terraform.tfstate"] * count)

    def test_ci_project_key_precedes_helper_fallback(self):
        helper = ROOT / ".pipelines" / "helpers" / "terraform" / "terraform-ci.yaml"
        for project_key, expected in (("", "helper/terraform.tfstate"),
                                      ("project/terraform.tfstate", "project/terraform.tfstate")):
            with self.subTest(project_key=project_key):
                rendered = expand(helper, {
                    "name": "infra", KEY_PARAMETER: "helper/terraform.tfstate",
                    "projectSpecs": {KEY_PARAMETER: project_key},
                })
                self.assertEqual(list(init_keys(rendered)), [expected])


if __name__ == "__main__":
    unittest.main()

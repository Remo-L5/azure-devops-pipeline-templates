import unittest

from template_preview import ROOT, expand


HELPERS = ROOT / ".pipelines" / "helpers"
TEMPLATES = (
    ("terraform/terraform.yaml", {}, "ado-devops-pool", 2),
    ("terraform/terraform-ci.yaml", {"name": "infra"}, "alz-mgmt", 2),
    ("powershell/azure-cli-powershell-check-apply.yaml",
     {"name": "check", "projectSpecs": {"scriptPath": "check.ps1",
                                      "serviceConnectionName": "sc"}}, "ado-devops-pool", 2),
    ("powershell/azure-cli-powershell-check.yaml",
     {"name": "check", "projectSpecs": {"scriptPath": "check.ps1",
                                      "serviceConnectionName": "sc"}}, "ado-devops-pool", 1),
)


def pools(rendered):
    return [job["pool"] for stage in rendered["stages"] for job in stage["jobs"]]


class HostedAgentTests(unittest.TestCase):
    def test_existing_default_and_custom_pools_are_preserved(self):
        for path, parameters, default, count in TEMPLATES:
            for image in (None, ""):
                for custom in (None, "existing-agents"):
                    with self.subTest(path=path, image=image, custom=custom):
                        inputs = dict(parameters)
                        if image is not None:
                            inputs["vmImage"] = image
                        if custom:
                            inputs["poolName"] = custom
                        rendered = expand(HELPERS / path, inputs)
                        self.assertEqual(pools(rendered),
                                         [{"name": custom or default}] * count)

    def test_direct_hosted_image_overrides_named_pool_in_every_job(self):
        for path, parameters, _, count in TEMPLATES:
            with self.subTest(path=path):
                rendered = expand(HELPERS / path, {
                    **parameters, "poolName": "unavailable-agents",
                    "vmImage": "ubuntu-latest",
                })
                self.assertEqual(pools(rendered), [{"vmImage": "ubuntu-latest"}] * count)

    def test_project_specs_image_precedence_and_empty_fallback(self):
        for path, parameters, _, count in TEMPLATES[1:]:
            for image, expected in (("ubuntu-24.04", "ubuntu-24.04"),
                                    ("", "ubuntu-latest")):
                with self.subTest(path=path, image=image):
                    rendered = expand(HELPERS / path, {
                        **parameters,
                        "vmImage": "ubuntu-latest",
                        "projectSpecs": {**parameters.get("projectSpecs", {}),
                                         "poolName": "unavailable-agents",
                                         "vmImage": image},
                    })
                    self.assertEqual(pools(rendered), [{"vmImage": expected}] * count)

    def test_cd_and_ci_forward_hosted_settings_without_self_hosted_jobs(self):
        projects = [
            {"name": "infra", "projectType": "terraform", "projectSpecs": {
                "vmImage": "ubuntu-latest", "poolName": "unavailable-agents",
            }},
            {"name": "preflight", "projectType": "powershell", "projectSpecs": {
                "vmImage": "ubuntu-latest", "poolName": "unavailable-agents",
                "scriptPath": "check.ps1", "serviceConnectionName": "sc",
            }},
        ]
        for entry, count in (("cd-template.yaml", 4), ("ci-template.yaml", 3)):
            with self.subTest(entry=entry):
                rendered = expand(ROOT / ".pipelines" / entry, {"projects": projects})
                self.assertEqual(pools(rendered), [{"vmImage": "ubuntu-latest"}] * count)

    def test_project_custom_pools_without_image_still_work_through_both_entries(self):
        projects = [
            {"name": "infra", "projectType": "terraform",
             "projectSpecs": {"poolName": "existing-agents", "vmImage": ""}},
            {"name": "preflight", "projectType": "powershell", "projectSpecs": {
                "poolName": "existing-agents", "vmImage": "",
                "scriptPath": "check.ps1", "serviceConnectionName": "sc",
            }},
        ]
        for entry, count in (("cd-template.yaml", 4), ("ci-template.yaml", 3)):
            with self.subTest(entry=entry):
                rendered = expand(ROOT / ".pipelines" / entry, {"projects": projects})
                self.assertEqual(pools(rendered), [{"name": "existing-agents"}] * count)


if __name__ == "__main__":
    unittest.main()

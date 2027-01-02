"""Protect HTTPS login redirects behind the cluster's TLS-terminating proxies."""

from ipaddress import ip_network
from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
APPS = ("sonarr", "radarr", "prowlarr")


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


class ServarrHttpsTests(unittest.TestCase):
    def test_trusted_forwarders_are_limited_to_the_expected_network(self):
        for app in APPS:
            with self.subTest(app=app):
                release = load("apps/" + app + "/helmrelease.yaml")
                controller = release["spec"]["values"]["controllers"][app]
                env = controller["containers"]["app"]["env"]
                name = app.upper() + "__SERVER__TRUSTEDNETWORKS"
                entries = [item for item in env if item["name"] == name]
                self.assertEqual(len(entries), 1)
                networks = [ip_network(value) for value in entries[0]["value"].split(",")]
                expected = "127.0.0.1/32" if app == "prowlarr" else "10.42.0.0/16"
                self.assertEqual(networks, [ip_network(expected)])
                self.assertNotIn("ASPNETCORE_FORWARDEDHEADERS_ENABLED",
                                 [item["name"] for item in env])

    def test_restarts_keep_the_existing_config_volume_single_writer(self):
        for app in APPS:
            with self.subTest(app=app):
                values = load("apps/" + app + "/helmrelease.yaml")["spec"]["values"]
                self.assertEqual(values["controllers"][app]["strategy"], "Recreate")
                self.assertEqual(values["persistence"]["config"]["existingClaim"],
                                 app + "-config")

    def test_ingresses_continue_to_require_tls(self):
        for app in APPS:
            with self.subTest(app=app):
                ingress = load("apps/" + app + "/ingress.yaml")
                self.assertEqual(ingress["metadata"]["annotations"][
                    "traefik.ingress.kubernetes.io/router.tls"], "true")
                self.assertEqual(ingress["spec"]["tls"][0]["hosts"],
                                 [app + ".homelab"])

    def test_prowlarr_requires_login_even_for_forwarded_local_addresses(self):
        values = load("apps/prowlarr/helmrelease.yaml")["spec"]["values"]
        env = values["controllers"]["prowlarr"]["containers"]["app"]["env"]
        self.assertEqual([entry for entry in env if entry["name"].startswith("PROWLARR__AUTH__")],
                         [{"name": "PROWLARR__AUTH__REQUIRED", "value": "Enabled"}])

    def test_prowlarr_only_sends_ingresses_through_the_loopback_proxy(self):
        values = load("apps/prowlarr/helmrelease.yaml")["spec"]["values"]
        ports = values["service"]["app"]["ports"]
        self.assertEqual(ports, {"http": {"port": 9696}, "http-ingress": {"port": 9697}})
        service = {"name": "prowlarr", "port": {"number": 9697}}
        tail = load("apps/prowlarr/ingress-prowlarr-tailscale.yaml")
        self.assertEqual(tail["spec"]["ingressClassName"], "tailscale")
        self.assertEqual(tail["spec"]["tls"], [{"hosts": ["prowlarr"]}])
        self.assertEqual(tail["spec"]["defaultBackend"]["service"], service)
        lan = load("apps/prowlarr/ingress.yaml")
        self.assertEqual(lan["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"], service)

        proxy = values["controllers"]["prowlarr"]["containers"]["ingress-proxy"]
        self.assertRegex(proxy["image"]["tag"], r"@sha256:[0-9a-f]{64}$")
        self.assertTrue(proxy["securityContext"]["readOnlyRootFilesystem"])
        self.assertTrue(proxy["securityContext"]["runAsNonRoot"])
        self.assertEqual(proxy["probes"]["readiness"]["spec"]["httpGet"], {"path": "/ping", "port": 9697})
        volumes = values["persistence"]
        self.assertEqual([name for name, volume in volumes.items()
                          if "globalMounts" in volume or "ingress-proxy" in volume["advancedMounts"]["prowlarr"]],
                         ["ingress-proxy"])
        config = load("apps/prowlarr/configmap.yaml")
        self.assertEqual(volumes["ingress-proxy"]["name"], config["metadata"]["name"])
        mount, = volumes["ingress-proxy"]["advancedMounts"]["prowlarr"]["ingress-proxy"]
        self.assertTrue(mount["readOnly"])
        self.assertIn(mount["path"], proxy["command"])
        directives = [line.strip() for line in config["data"][mount["subPath"]].splitlines()]
        for directive in (":9697 {", "reverse_proxy 127.0.0.1:9696 {", "request_header -X-Forwarded-*",
                          "header_up -Forwarded", "header_up -X-Real-IP", "header_up -X-Forwarded-For",
                          "header_up -X-Forwarded-Host", "header_up X-Forwarded-Proto https"):
            self.assertIn(directive, directives)

    def test_prowlarr_separates_ingress_and_direct_client_peers(self):
        self.assertIn("networkpolicy.yaml", load("apps/prowlarr/kustomization.yaml")["resources"])
        policy = load("apps/prowlarr/networkpolicy.yaml")
        self.assertEqual(policy["metadata"]["namespace"], "media")
        spec = policy["spec"]
        self.assertEqual(spec["policyTypes"], ["Ingress"])
        peers = {}
        for rule in spec["ingress"]:
            port, = rule["ports"]
            self.assertEqual(port["protocol"], "TCP")
            peers.setdefault(port["port"], []).extend(rule["from"])
        self.assertEqual(set(peers), {9696, 9697})

        def labels(app, instance=None):
            return {"app.kubernetes.io/name": app, "app.kubernetes.io/instance": instance or app}

        def peer(namespace, selector):
            result = {"podSelector": {"matchLabels": selector}}
            if namespace != "media":
                result["namespaceSelector"] = {"matchLabels": {"kubernetes.io/metadata.name": namespace}}
            return result

        self.assertEqual(spec["podSelector"], {"matchLabels": labels("prowlarr")})
        tail = load("apps/prowlarr/ingress-prowlarr-tailscale.yaml")
        self.assertCountEqual(peers[9697], [
            peer("kube-system", labels("traefik", "traefik-kube-system")),
            peer("tailscale", {
                "tailscale.com/managed": "true",
                "tailscale.com/parent-resource-type": "ingress",
                "tailscale.com/parent-resource-ns": "media",
                "tailscale.com/parent-resource": tail["metadata"]["name"],
            }),
        ])
        self.assertCountEqual(peers[9696], [
            *(peer("media", labels(app)) for app in ("sonarr", "radarr", "bookshelf")),
            peer("media", {"app.kubernetes.io/name": "prowlarr-acquisition-policy"}),
            peer("siloarr", labels("whisparr")),
        ])

    def test_homepage_links_start_on_https_for_both_access_modes(self):
        for path, suffix in (
            ("charts/homepage/values.yaml", ".homelab"),
            ("apps/homepage/helmrelease-tailscale.yaml", ".tail4217c.ts.net"),
        ):
            document = load(path)
            config = document.get("spec", {}).get("values", document)["config"]
            links = {
                name.lower(): service["href"]
                for group in config["services"]
                for entries in group.values()
                for entry in entries
                for name, service in entry.items()
            }
            for app in APPS:
                with self.subTest(path=path, app=app):
                    self.assertEqual(links[app], "https://" + app + suffix)


if __name__ == "__main__":
    unittest.main()

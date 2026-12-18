"""Vérifie que les chemins de documents cités dans AMORCE.md, AGENTS.md et protocole.md
(home live du coffre) existent sur disque ET sont bien cités tels quels dans ces docs.
Skip en CI : le coffre n'y existe pas (même pattern que les tests jsonschema).
Créé le 2026-12-18 sur ordre de Simon ; une première version a détecté de vrais chemins
erronés dans les docs (HISTORIQUE.md et notes/ mal localisés), corrigés depuis.
"""

from __future__ import annotations

import unittest
from pathlib import Path

SECURE = Path("/srv/secure/ai-pricing")
HOME = SECURE / "roles" / "lead-ai-pricing"
REPO = Path("/home/ai-pricing/ai-pricing")

# (document qui cite, chemin cité) — chemins réels vérifiés sur disque le 2026-12-18.
CITED = [
    (HOME / "AMORCE.md", HOME / "prompts" / "protocol-lead-ai-pricing.md"),
    (HOME / "AMORCE.md", SECURE / "HISTORIQUE.md"),
    (HOME / "AMORCE.md", SECURE / "notes" / "suivi-de-taches.md"),
    (HOME / "AGENTS.md", HOME / "prompts" / "protocol-lead-ai-pricing.md"),
    (HOME / "AGENTS.md", SECURE / "HISTORIQUE.md"),
    (HOME / "AGENTS.md", SECURE / "notes" / "suivi-de-taches.md"),
    (HOME / "AGENTS.md", SECURE / "notes"),
    (HOME / "AGENTS.md", HOME / "AMORCE.md"),
    (HOME / "AGENTS.md", HOME / "AGENTS.md"),
    (HOME / "prompts" / "protocol-lead-ai-pricing.md", SECURE / "HISTORIQUE.md"),
    (HOME / "prompts" / "protocol-lead-ai-pricing.md", SECURE / "notes"),
    (HOME / "prompts" / "protocol-lead-ai-pricing.md", SECURE / "notes" / "suivi-de-taches.md"),
    (HOME / "prompts" / "protocol-lead-ai-pricing.md", HOME / "AGENTS.md"),
    (HOME / "prompts" / "protocol-lead-ai-pricing.md", HOME / "AMORCE.md"),
    (REPO, REPO / "AGENTS.md"),
    (REPO, REPO / "pricing.json"),
    (REPO, REPO / "pricing.schema.json"),
]


@unittest.skipUnless(SECURE.is_dir() and HOME.is_dir(), "coffre absent (CI GitHub)")
class TestDocumentedPaths(unittest.TestCase):
    def test_cited_paths_exist_and_are_cited(self) -> None:
        problems = []
        for doc, target in CITED:
            if not target.exists():
                problems.append(f"absent du disque : {target}")
                continue
            if doc.is_file() and str(target) not in doc.read_text(encoding="utf-8"):
                problems.append(f"{doc.name} ne cite pas {target}")
        self.assertEqual(problems, [], " ; ".join(problems))

    def test_suivi_de_taches_est_une_checklist_datee(self) -> None:
        text = (SECURE / "notes" / "suivi-de-taches.md").read_text(encoding="utf-8")
        self.assertIn("Mis à jour :", text)
        self.assertIn("- [ ]", text, "aucune tâche ouverte")
        self.assertIn("- [x]", text, "aucune tâche faite")


if __name__ == "__main__":
    unittest.main()

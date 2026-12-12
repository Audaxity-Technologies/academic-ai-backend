"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def generated_files_stay_in_the_test(tmp_path, monkeypatch):
    """Generated class materials go to the test's own folder, never `outputs/`.

    Deck and PDF tests used to write real files into outputs/class_materials on
    every run: about sixty orphaned .pptx files had built up beside the demo's
    own materials.
    """
    from app.services import class_material_service

    monkeypatch.setattr(class_material_service, "MATERIAL_DIR",
                        tmp_path / "class_materials")

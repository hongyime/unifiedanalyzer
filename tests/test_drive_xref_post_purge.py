"""drive_face_xref must re-apply the unsafe-link purge after inserting.

Regression 2026-12-06: drive_cross_ref_knn ran after the clustering-time purge
and left 3 clusters mapped to 2 entities each, failing readiness
face_identity_safety.
"""
import inspect


def test_drive_knn_purges_after_insert():
    from src.pipeline import face_clustering as fc

    src = inspect.getsource(fc.propagate_drive_faces_via_knn)
    insert_at = src.index("INSERT INTO public.entity_faces")
    purge_at = src.index("await purge_unsafe_entity_face_links()")
    assert purge_at > insert_at
    assert "drive_cross_ref_knn" in fc._DERIVED_PROPAGATION_METHODS

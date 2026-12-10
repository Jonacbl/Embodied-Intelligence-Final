from contextlib import contextmanager

import mujoco
from grasp_smoke import TARGET_BOWL


@contextmanager
def stress_condition(env, variable, value):
    """Apply one physical parameter for a trial and restore the scene afterward."""
    if variable is None:
        yield
        return

    model, data = env.sim.model._model, env.sim.data._data
    bowl = env.env.obj_body_id[TARGET_BOWL]
    if variable == "bowl_friction":
        surfaces = model.geom_bodyid == bowl
        original = model.geom_friction[surfaces, 0].copy()
        model.geom_friction[surfaces, 0] = value
        try:
            yield
        finally:
            model.geom_friction[surfaces, 0] = original
    elif variable == "bowl_mass_scale":
        original_mass = model.body_mass[bowl]
        original_inertia = model.body_inertia[bowl].copy()
        try:
            model.body_mass[bowl] = original_mass * value
            model.body_inertia[bowl] = original_inertia * value
            mujoco.mj_setConst(model, data)
            yield
        finally:
            model.body_mass[bowl] = original_mass
            model.body_inertia[bowl] = original_inertia
            mujoco.mj_setConst(model, data)
    else:
        raise ValueError(f"Unknown stress variable: {variable}")


def table_sliding_friction(arm, bowl_id):
    table = arm.model.geom("table_collision").id
    contacts = set()
    for contact in arm.data.contact:
        if contact.geom1 == table and arm.model.geom_bodyid[contact.geom2] == bowl_id:
            contacts.add(float(contact.friction[0]))
        elif contact.geom2 == table and arm.model.geom_bodyid[contact.geom1] == bowl_id:
            contacts.add(float(contact.friction[0]))
    return sorted(contacts)

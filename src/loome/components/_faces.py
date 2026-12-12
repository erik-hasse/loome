"""Unit-side D-sub drawings. The key marks the wide edge, even on inverted units."""

from loome.connectors import Cavity, ConnectorFace

# (row size, left inset in contact pitches), in the orientation of the unit drawing.
_ROWS = {
    "DE9": ((5, 0), (4, 0.5)),
    "DA15": ((8, 0), (7, 0.5)),
    "DB25": ((13, 0), (12, 0.5)),
    "DC37": ((19, 0), (18, 0.5)),
    "DD50": ((17, 0), (16, 0.5), (17, 0)),
    "HD15": ((5, 0.5), (5, 0), (5, 0.5)),
    "HD62": ((21, 0), (21, 0.5), (20, 1)),
}


def dsub(pattern: str, *, right: bool = False, reserved: tuple[int, ...] = ()) -> ConnectorFace:
    """Number each row from the indicated end. HD inserts have asymmetric offsets."""
    cavities = []
    for y, (count, inset) in enumerate(_ROWS[pattern]):
        for i in range(count):
            number = len(cavities) + 1
            x = inset + (count - 1 - i if right else i)
            cavities.append(Cavity(number, x, y, reserved=number in reserved))
    return ConnectorFace(f"{pattern} unit · wide edge up", tuple(cavities))

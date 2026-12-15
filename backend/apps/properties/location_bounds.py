PROPERTY_AREA_POLYGON = (
    (30.55, 78.25),
    (30.55, 79.12),
    (30.3, 79.2),
    (30.05, 79.03),
    (29.95, 78.7),
    (30.05, 78.35),
    (30.25, 78.25),
)


def is_within_property_area(latitude, longitude):
    latitude = float(latitude)
    longitude = float(longitude)
    is_inside = False

    for index, (current_latitude, current_longitude) in enumerate(PROPERTY_AREA_POLYGON):
        previous_latitude, previous_longitude = PROPERTY_AREA_POLYGON[index - 1]
        cross_product = (longitude - current_longitude) * (previous_latitude - current_latitude) - (
            latitude - current_latitude
        ) * (previous_longitude - current_longitude)
        is_on_boundary = (
            abs(cross_product) < 1e-8
            and min(current_longitude, previous_longitude) - 1e-8
            <= longitude
            <= max(current_longitude, previous_longitude) + 1e-8
            and min(current_latitude, previous_latitude) - 1e-8
            <= latitude
            <= max(current_latitude, previous_latitude) + 1e-8
        )
        if is_on_boundary:
            return True

        crosses_latitude = (current_latitude > latitude) != (previous_latitude > latitude)
        if crosses_latitude:
            crossing_longitude = (
                (previous_longitude - current_longitude) * (latitude - current_latitude)
            ) / (previous_latitude - current_latitude) + current_longitude
            if longitude < crossing_longitude:
                is_inside = not is_inside

    return is_inside
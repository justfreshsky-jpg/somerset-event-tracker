CENTRAL_TOWNS = set(['Carteret', 'Jamesburg', 'Parlin', 'South River', 'Metuchen', 'Hamilton Township', 'Basking Ridge', 'Plainfield', 'Somerset', 'Franklin Township', 'New Brunswick', 'North Brunswick',
    'Piscataway', 'East Brunswick', 'South Brunswick', 'South Brunswick Township', 'Monmouth Junction',
    'Woodbridge Township', 'Fords', 'Edison', 'Bridgewater', 'Somerville', 'Hillsborough', 'Princeton',
    'Trenton', 'Lawrenceville', 'Hamilton', 'West Windsor', 'West Windsor Township', 'Princeton Junction',
    'East Windsor', 'East Windsor Township', 'Freehold', 'Marlboro', 'Middletown',
    'Ewing', 'Lawrence Township', 'Mercerville', 'Old Bridge Township', 'Old Bridge', 'Sayreville', 'Perth Amboy', 'Flemington', 'Toms River', 'Jackson'])

def relevant(event):
    return event["kind"] in {"regional", "national", "online"} or event["state"] == "NJ" and event["city"] in CENTRAL_TOWNS

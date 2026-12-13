"""Names shown to players for the built-in (legacy) controller templates.

The keys of bindingsData.supportedDevices are internal ('SaitekX56',
'VPC-ALPHA-Right', 'T-Rudder'). Every page that lists controllers (home,
/stats, What's new, /transpose) shows the name below instead, so the same
controller has the same name everywhere, written like the published photo
cards: brand first, then the model as the maker spells it.
"""
import re

LEGACY_NAMES = {
    'CHCombatStick': 'CH Products Combatstick',
    'CHFighterStick': 'CH Products Fighterstick',
    # the template says CH, but the ID (06A3) and the picture are Saitek's quadrant
    'CHProFlightThrottleQuadrant': 'Saitek Pro Flight Throttle Quadrant',
    'CHProPedals': 'CH Products Pro Pedals',
    'CHProThrottle': 'CH Products Pro Throttle',
    'CHThrottleQuadrant': 'CH Products Throttle Quadrant',
    'CobraM5': 'Cobra M5',
    'Cougar': 'Thrustmaster MFD Cougar',
    'DS4': 'Sony DualShock 4',
    'GamePad': 'Gamepad (Xbox layout)',
    'Gladiator': 'VKB Gladiator (Mk.II)',
    'HotasCougar': 'Thrustmaster HOTAS Cougar',
    'Logitech710WirelessGamepad': 'Logitech F710 Wireless Gamepad',
    'LogitechExtreme3DPro': 'Logitech Extreme 3D Pro',
    'LogitechG940': 'Logitech G940',
    'LogitechG940Pedals': 'Logitech G940 Rudder Pedals',
    'LogitechGTWheel': 'Logitech Driving Force GT',
    'MFGCrosswind': 'MFG Crosswind Rudder Pedals',
    'Sabretooth': 'Razer Sabertooth',
    'SaitekFLY5': 'Saitek Cyborg F.L.Y. 5',
    'SaitekProFlightCombatPedals': 'Saitek Pro Flight Combat Rudder Pedals',
    'SaitekProFlightPedals': 'Saitek Pro Flight Rudder Pedals',
    'SaitekX45': 'Saitek X45',
    'SaitekX52': 'Saitek X52',
    'SaitekX52Pro': 'Saitek X52 Pro',
    'SaitekX55': 'Saitek X55 Rhino',
    'SaitekX56': 'Logitech X56 (Saitek X56 Rhino)',
    'SidePanelControlDeck': 'Saitek Side Panel Control Deck',
    'SlawBF109Pedals': 'Slaw Device BF-109 Rudder Pedals',
    'T-Rudder': 'Thrustmaster T.Flight Rudder Pedals',
    'T16000M': 'Thrustmaster T.16000M',
    'T16000MFCS': 'Thrustmaster T.16000M FCS',
    'TCASidestickLeft': 'Thrustmaster TCA Sidestick Airbus Left',
    'TCASidestickRight': 'Thrustmaster TCA Sidestick Airbus Right',
    'TFlightHOTASX': 'Thrustmaster T.Flight HOTAS X',
    'TFlightStickX': 'Thrustmaster T.Flight Stick X',
    'TPR-Rudder': 'Thrustmaster TPR Rudder Pedals',
    'ThrustMasterHOTAS4': 'Thrustmaster T.Flight HOTAS 4',
    'VKB-GNX-WWII-Throttle': 'VKB GNX WWII Throttle',
    'VKB-Gladiator-NXT-Premium-Left': 'VKB Gladiator NXT Premium Left',
    'VKB-Gladiator-NXT-Premium-Left-OTA': 'VKB Gladiator NXT Premium Left + Omni Throttle Adapter',
    'VKB-Gladiator-NXT-Premium-Right': 'VKB Gladiator NXT Premium Right',
    'VKB-Gladiator-NXT-Premium-Right-OTA': 'VKB Gladiator NXT Premium Right + Omni Throttle Adapter',
    'VKB-Kosmosima-SCG-Left': 'VKB Kosmosima SCG Left',
    'VKB-Kosmosima-SCG-Right': 'VKB Kosmosima SCG Right',
    'VKB-STECS-VC1': 'VKB STECS Modern Throttle (virtual controller 1)',
    'VKB-STECS-VC2': 'VKB STECS Modern Throttle (virtual controller 2)',
    'VPC-ALPHA-Left': 'VIRPIL Constellation ALPHA Left',
    'VPC-ALPHA-Left-Custom': 'VIRPIL Constellation ALPHA Left (custom numbering)',
    'VPC-ALPHA-Prime-Left': 'VIRPIL Constellation ALPHA Prime Left',
    'VPC-ALPHA-Prime-Right': 'VIRPIL Constellation ALPHA Prime Right',
    'VPC-ALPHA-Right': 'VIRPIL Constellation ALPHA Right',
    'VPC-ALPHA-Right-Custom': 'VIRPIL Constellation ALPHA Right (custom numbering)',
    'VPC-Control-Panel-2': 'VIRPIL Control Panel #2',
    'VPC-FLNKR-Right': 'VIRPIL FLNKR Right',
    'VPC-MongoosT-50CM2-Throttle': 'VIRPIL MongoosT-50CM2 Throttle',
    'VPC-MongoosT-50CM3-Throttle': 'VIRPIL MongoosT-50CM3 Throttle',
    'VPC-MongoosT-50CM3-Throttle-32B': 'VIRPIL MongoosT-50CM3 Throttle (32-button mode)',
    'VPC-WarBRD-DELTA-Left': 'VIRPIL WarBRD + Constellation DELTA Left',
    'VPC-WarBRD-DELTA-Right': 'VIRPIL WarBRD + Constellation DELTA Right',
    'Warthog': 'Thrustmaster HOTAS Warthog',
    'Winwing-Orion-Throttle-2-F18-Handle': 'WINCTRL Orion Throttle Base II + F/A-18 Handles',
    'Winwing-Ursa-Minor-Fighter-Left': 'WINCTRL URSA MINOR Fighter Flightstick Left',
    'Winwing-Ursa-Minor-Fighter-Right': 'WINCTRL URSA MINOR Fighter Flightstick Right',
    'XBox': 'Xbox Controller',
    'XBoxElite': 'Xbox Elite Controller',
}


def readable(key):
    """'SaitekX56' -> 'Saitek X56', 'VKB-Gladiator-NXT' -> 'VKB Gladiator NXT'."""
    return re.sub(r'(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Z][a-z])', ' ', key).replace('-', ' ')


def legacy_name(key):
    """Name shown for a built-in template key; a key missing from the table stays readable."""
    return LEGACY_NAMES.get(key) or readable(key)

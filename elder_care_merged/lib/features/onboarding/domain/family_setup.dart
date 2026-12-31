import 'package:flutter/foundation.dart';

enum CareMode {
  myself(
    'Myself',
    'Manage my personal health records, medications and appointments.',
  ),
  dependents(
    'My Parents / Dependents',
    'Manage health information and care activities for my loved ones.',
  ),
  family(
    'Myself and My Family',
    'Manage my health and my family’s health in one place.',
  );

  final String label;
  final String description;
  const CareMode(this.label, this.description);
}

class FamilyProfile {
  final String relationship;
  final String name;
  final DateTime dateOfBirth;
  final String gender;
  final String? bloodGroup;
  final String conditions;
  final String allergies;

  const FamilyProfile({
    required this.relationship,
    required this.name,
    required this.dateOfBirth,
    required this.gender,
    this.bloodGroup,
    this.conditions = '',
    this.allergies = '',
  });
}

/// App-owned demo state. No details are written to disk or sent to ABHA.
class FamilySetupStore {
  String userName = 'Arjun';
  CareMode? careMode;
  List<FamilyProfile> profiles = const [];
  Map<String, String> abhaDetails = const {};
  final ValueNotifier<int> selectedProfileIndex = ValueNotifier<int>(0);

  void selectProfile(int index) {
    final total = effectiveDemoProfiles.length;
    if (total == 0) {
      selectedProfileIndex.value = 0;
      return;
    }
    selectedProfileIndex.value = index.clamp(0, total - 1);
  }

  List<({String id, String name, String relationship})>
  get effectiveDemoProfiles {
    if (profiles.isNotEmpty) {
      return [
        for (var i = 0; i < profiles.length; i++)
          (
            id: 'demo-$i-${profiles[i].name}',
            name: profiles[i].name,
            relationship: profiles[i].relationship,
          ),
      ];
    }
    final selfName = userName.trim().isEmpty ? 'Arjun' : userName.trim();
    return [
      (id: 'demo-father', name: 'Rajesh', relationship: 'father'),
      (id: 'demo-mother', name: 'Lakshmi', relationship: 'mother'),
      (id: 'demo-self', name: selfName, relationship: 'self'),
    ];
  }

  ({String id, String name, String relationship}) get activeDemoProfile {
    final items = effectiveDemoProfiles;
    final idx = selectedProfileIndex.value.clamp(0, items.length - 1);
    return items[idx];
  }

  void clear() {
    userName = 'Arjun';
    careMode = null;
    profiles = const [];
    abhaDetails = const {};
    selectedProfileIndex.value = 0;
  }

  void save({
    required String name,
    required CareMode mode,
    required List<FamilyProfile> members,
    required Map<String, String> abha,
  }) {
    userName = name;
    careMode = mode;
    profiles = List.unmodifiable(members);
    abhaDetails = Map.unmodifiable(abha);
    selectedProfileIndex.value = 0;
  }

  String get dashboardProfile {
    final active = activeDemoProfile;
    final rel = active.relationship.trim().toLowerCase();
    if (rel == 'myself' || rel == 'self') return 'My profile';
    return '${active.name}’s profile';
  }
}

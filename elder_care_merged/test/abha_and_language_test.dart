import 'package:elder_care/app/localization/app_language_controller.dart';
import 'package:elder_care/app/theme/app_theme.dart';
import 'package:elder_care/features/auth/data/repositories/abha_settings_store.dart';
import 'package:elder_care/features/auth/presentation/screens/abha_settings_screen.dart';
import 'package:elder_care/features/auth/presentation/screens/language_selection_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _MemoryLanguageStore implements LanguagePreferenceStore {
  String? value;
  @override
  Future<String?> read() async => value;
  @override
  Future<void> write(String value) async {
    this.value = value;
  }
}

class _MemoryAbhaSettingsStore extends AbhaSettingsStore {
  final Map<String, AbhaProfileSettings> saved = {};
  @override
  Future<AbhaProfileSettings> load(String profileKey) async =>
      saved[profileKey] ?? const AbhaProfileSettings();
  @override
  Future<void> save(String profileKey, AbhaProfileSettings settings) async {
    saved[profileKey] = settings;
  }
}

void main() {
  test('Includes English plus all 22 scheduled Indian languages', () {
    expect(kIndianLanguageOptions.length, 23);
    final codes = kIndianLanguageOptions.map((l) => l.code).toSet();
    expect(
      codes.containsAll(['en', 'hi', 'ta', 'te', 'ml', 'kn', 'bn', 'mr']),
      isTrue,
    );
    expect(
      codes.containsAll(['as', 'brx', 'doi', 'gu', 'ks', 'kok', 'mai']),
      isTrue,
    );
    expect(
      codes.containsAll(['mni', 'ne', 'or', 'pa', 'sa', 'sat', 'sd', 'ur']),
      isTrue,
    );
  });

  testWidgets('LanguageSelectionScreen saves chosen Indian language', (
    tester,
  ) async {
    final store = _MemoryLanguageStore();
    final controller = AppLanguageController(store: store);

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme,
        home: Builder(
          builder: (context) => Scaffold(
            body: Center(
              child: ElevatedButton(
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) =>
                        LanguageSelectionScreen(controller: controller),
                  ),
                ),
                child: const Text('Open'),
              ),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();

    expect(find.text('Choose your language'), findsOneWidget);
    expect(find.text('हिन्दी'), findsOneWidget);

    await tester.scrollUntilVisible(find.text('தமிழ்'), 250);
    await tester.tap(find.text('தமிழ்'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();

    expect(controller.code, 'ta');
    expect(store.value, 'ta');
  });

  testWidgets(
    'AbhaSettingsScreen renders details, toggles, locker sheet and disconnect flow',
    (tester) async {
      final abhaStore = _MemoryAbhaSettingsStore();
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: AbhaSettingsScreen(
            profileKey: 'test-rajesh',
            name: 'Rajesh Sharma',
            gender: 'male',
            dateOfBirth: DateTime(1965, 5, 12),
            abhaNumber: '91000000000001',
            abhaVerified: true,
            settingsStore: abhaStore,
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('ABHA Settings'), findsOneWidget);
      expect(find.textContaining('91-0000-0000-0001'), findsOneWidget);
      expect(find.text('91000000000001@abdm'), findsNothing);
      expect(find.text('Add to Google Wallet'), findsOneWidget);

      await tester.drag(find.byType(ListView), const Offset(0, -400));
      await tester.pumpAndSettle();
      expect(find.text('Gmail Records'), findsOneWidget);
      expect(find.text('Self Assessment'), findsOneWidget);

      await tester.drag(find.byType(ListView), const Offset(0, -400));
      await tester.pumpAndSettle();
      expect(find.text('Heart Rate'), findsOneWidget);
      expect(find.text('Step Count'), findsOneWidget);
      expect(find.text('Body Mass Index'), findsOneWidget);

      await tester.drag(find.byType(ListView), const Offset(0, -400));
      await tester.pumpAndSettle();
      expect(
        find.text('Remove ABHA profile from Elder Care'),
        findsOneWidget,
      );
      await tester.tap(find.text('Remove ABHA profile from Elder Care'));
      await tester.pumpAndSettle();
      expect(find.text('Remove ABHA profile?'), findsOneWidget);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(find.text('Remove ABHA profile?'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
}

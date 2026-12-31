import 'dart:convert';

import 'package:elder_care/features/auth/presentation/screens/add_profile_screen.dart';
import 'package:elder_care/features/records/data/repositories/lab_report_api_repository.dart';
import 'package:elder_care/features/records/domain/entities/lab_report.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';

import 'live_lab_report_test.dart' as fixtures;
import 'support/auth_api_fakes.dart';

// Small synthetic image, no patient photo is used in tests.
const png =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';

void main() {
  testWidgets(
    'camera and gallery photo choices send the selected image with the profile edit',
    (tester) async {
      tester.view.physicalSize = const Size(900, 1600);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final pickedSources = <ImageSource>[];
      Map<String, dynamic>? sent;
      final auth = await fixtures.signedIn((request) async {
        expectSync(request.method, 'PATCH');
        expectSync(request.url.path, endsWith('/parent-id'));
        sent = jsonDecode(request.body) as Map<String, dynamic>;
        return apiResponse({
          ...sent!,
          'id': 'parent-id',
          'relationship_type': 'father',
        });
      });
      final repo = LabReportApiRepository(auth);
      final patient = PatientChoice(
        id: 'parent-id',
        name: 'Test Parent',
        relationship: 'father',
        dateOfBirth: DateTime(1965, 1, 1),
        gender: 'male',
      );
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => AddProfileScreen(
                      repository: repo,
                      existingProfile: patient,
                      pickPhoto: (source) async {
                        pickedSources.add(source);
                        return XFile.fromData(
                          base64Decode(png),
                          mimeType: 'image/png',
                          name: 'test.png',
                        );
                      },
                    ),
                  ),
                ),
                child: const Text('Edit test parent'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Edit test parent'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Add profile photo'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Take a photo'));
      await tester.pumpAndSettle();
      expect(find.text('Change profile photo'), findsOneWidget);
      await tester.tap(find.text('Change profile photo'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Choose from gallery'));
      await tester.pumpAndSettle();
      expect(pickedSources, [ImageSource.camera, ImageSource.gallery]);
      await tester.ensureVisible(find.text('Review & Save Profile'));
      await tester.tap(find.text('Review & Save Profile'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Confirm'));
      await tester.pumpAndSettle();
      expect(sent?['photo_base64'], png);
      expect(find.text('Edit test parent'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  test('profile JSON decodes each private photo independently', () {
    final first = PatientChoice.fromJson({
      'id': 'father',
      'full_name': 'Test Father',
      'relationship_type': 'father',
      'photo_base64': png,
    });
    final second = PatientChoice.fromJson({
      'id': 'mother',
      'full_name': 'Test Mother',
      'relationship_type': 'mother',
    });
    expect(first.photoBytes, base64Decode(png));
    expect(second.photoBytes, isNull);
  });
}

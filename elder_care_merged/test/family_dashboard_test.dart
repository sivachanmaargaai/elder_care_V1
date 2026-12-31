import 'dart:async';

import 'package:elder_care/app/routes/app_routes.dart';
import 'package:elder_care/app/theme/app_theme.dart';
import 'package:elder_care/features/dashboard/data/repositories/dashboard_mock_repository.dart';
import 'package:elder_care/features/dashboard/domain/entities/dashboard_data.dart';
import 'package:elder_care/features/dashboard/domain/repositories/dashboard_repository.dart';
import 'package:elder_care/features/dashboard/presentation/screens/family_dashboard_screen.dart';
import 'package:elder_care/features/onboarding/domain/family_setup.dart';
import 'package:elder_care/shared/widgets/app_bottom_navigation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class ControlledDashboardRepository implements DashboardRepository {
  final requests = <Completer<DashboardData>>[];

  @override
  Future<DashboardData> fetchDashboard() {
    final request = Completer<DashboardData>();
    requests.add(request);
    return request.future;
  }
}

const emptyDashboard = DashboardData(
  userName: 'Arjun',
  initials: 'AR',
  familyProfile: 'Father',
  vitals: [],
  heartRateTrend: [],
  careTasks: [],
);

void main() {
  testWidgets('Dashboard handles loading, error, retry, and empty responses', (
    tester,
  ) async {
    final repository = ControlledDashboardRepository();
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme,
        home: FamilyDashboardScreen(repository: repository),
      ),
    );
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    repository.requests.single.completeError(Exception('Test failure'));
    await tester.pumpAndSettle();
    expect(find.text('Unable to load the dashboard.'), findsOneWidget);
    await tester.tap(find.text('Try again'));
    await tester.pump();
    expect(repository.requests, hasLength(2));
    repository.requests.last.complete(emptyDashboard);
    await tester.pumpAndSettle();
    expect(find.text('No dashboard information available.'), findsOneWidget);
    await tester.tap(find.text('Try again'));
    await tester.pump();
    final data = await tester.runAsync(
      () => const DashboardMockRepository().fetchDashboard(),
    );
    repository.requests.last.complete(data!);
    await tester.pumpAndSettle();
    expect(find.text('Good morning, Arjun'), findsOneWidget);
  });

  testWidgets(
    'Dashboard fits phone and web widths with both themes and larger text',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      for (final size in [
        const Size(320, 640),
        const Size(390, 844),
        const Size(1024, 768),
      ]) {
        tester.view.physicalSize = size;
        for (final dark in [false, true]) {
          await tester.pumpWidget(
            MaterialApp(
              theme: dark ? AppTheme.darkTheme : AppTheme.lightTheme,
              builder: (context, child) => MediaQuery(
                data: MediaQuery.of(
                  context,
                ).copyWith(textScaler: const TextScaler.linear(1.5)),
                child: child!,
              ),
              home: const FamilyDashboardScreen(
                repository: DashboardMockRepository(),
              ),
            ),
          );
          await tester.pump(const Duration(seconds: 1));
          await tester.pumpAndSettle();
          expect(find.text('Good morning, Arjun'), findsOneWidget);
          expect(find.text('120/80'), findsOneWidget);
          await tester.ensureVisible(find.text('Health trends'));
          await tester.ensureVisible(find.text('Morning medication'));
          await tester.ensureVisible(
            find.text('Sample data only · No live device is connected.'),
          );
          expect(tester.takeException(), isNull);
          await tester.pumpWidget(const SizedBox());
        }
      }
    },
  );

  testWidgets('Unfinished tabs show placeholders and keep Home selected', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme,
        home: const FamilyDashboardScreen(
          repository: DashboardMockRepository(),
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Care'));
    await tester.pumpAndSettle();
    expect(find.text('Care screen will be added later.'), findsOneWidget);
    expect(
      tester.widget<AppBottomNavigation>(find.byType(AppBottomNavigation)).selectedIndex,
      0,
    );
  });

  testWidgets(
    'Shared navigation opens Records and returns Home without stacking routes',
    (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          routes: AppRoutes.routes,
          home: const FamilyDashboardScreen(
            repository: DashboardMockRepository(),
          ),
        ),
      );
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Records'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      expect(
        find.text('Manage your family’s medical documents.'),
        findsOneWidget,
      );
      expect(
        tester.widget<AppBottomNavigation>(find.byType(AppBottomNavigation)).selectedIndex,
        1,
      );
      expect(
        Navigator.of(tester.element(find.byType(AppBottomNavigation))).canPop(),
        isFalse,
      );
      await tester.tap(find.text('Home'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 1));
      await tester.pumpAndSettle();
      expect(find.text('Good morning, Arjun'), findsOneWidget);
      expect(
        tester.widget<AppBottomNavigation>(find.byType(AppBottomNavigation)).selectedIndex,
        0,
      );
      expect(
        Navigator.of(tester.element(find.byType(AppBottomNavigation))).canPop(),
        isFalse,
      );
    },
  );

  testWidgets(
    'Switching profiles on Home updates sample vitals, trends and care tasks',
    (tester) async {
      final setup = FamilySetupStore();
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: FamilyDashboardScreen(
            demoSetup: setup,
            repository: const DashboardMockRepository(userName: 'Siva'),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Default demo profile is Father
      expect(find.text('Amlodipine 5 mg'), findsOneWidget);
      expect(find.text('Cardiology follow-up'), findsOneWidget);

      // Switch to Mother via shared dropdown on Home
      await tester.tap(find.byKey(const ValueKey('profile_switcher_dropdown')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('profile_switcher_option_demo-mother')),
      );
      await tester.pumpAndSettle();
      expect(find.text('Thyroxine 50 mcg'), findsOneWidget);
      expect(find.text('Calcium + Vitamin D3'), findsOneWidget);
      expect(find.text('Amlodipine 5 mg'), findsNothing);
      expect(setup.activeDemoProfile.relationship, 'mother');

      // Switch to Self via shared dropdown on Home
      await tester.tap(find.byKey(const ValueKey('profile_switcher_dropdown')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('profile_switcher_option_demo-self')),
      );
      await tester.pumpAndSettle();
      expect(find.text('Vitamin D3 60K'), findsOneWidget);
      expect(find.text('Thyroxine 50 mcg'), findsNothing);
      expect(setup.activeDemoProfile.relationship, 'self');
    },
  );
}

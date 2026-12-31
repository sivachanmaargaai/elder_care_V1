import 'dart:async';

import 'package:flutter/material.dart';
import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/domain/entities/lab_report.dart';

class AbhaSandbox extends StatefulWidget {
  final PatientChoice patient;
  final LabReportApiRepository repository;
  final Map<String, dynamic>? initial;

  const AbhaSandbox({
    super.key,
    required this.patient,
    required this.repository,
    this.initial,
  });

  @override
  State<AbhaSandbox> createState() => _AbhaSandboxState();
}

class _AbhaSandboxState extends State<AbhaSandbox> {
  static const fields = {
    'firstName': 'First name',
    'lastName': 'Last name',
    'yearOfBirth': 'Birth year',
    'monthOfBirth': 'Birth month',
    'dayOfBirth': 'Birth day',
    'gender': 'Gender (M, F or O)',
    'address': 'Street address',
    'stateName': 'State',
    'stateCode': 'State code (2 digits)',
    'districtName': 'District',
    'districtCode': 'District code (3 digits)',
    'pinCode': 'PIN code (6 digits)',
  };
  final inputs = <String, TextEditingController>{};
  late Map<String, dynamic> result = widget.initial ?? {};
  String get stage => result['stage'] ?? 'start';
  String journey = 'link';
  String method = 'mobile';
  String? selected;
  String? error;
  bool consent = false;
  bool busy = false;
  bool passwordLogin = false;
  DateTime? resendAt;
  Timer? challengeTimer;

  @override
  void dispose() {
    challengeTimer?.cancel();
    for (final controller in inputs.values) {
      controller.dispose();
    }
    super.dispose();
  }

  String value(String key) => inputs[key]?.text.trim() ?? '';

  Widget field(
    String key,
    String label, {
    bool hidden = false,
    bool numeric = false,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: TextField(
        controller: inputs.putIfAbsent(key, TextEditingController.new),
        enabled: !busy,
        obscureText: hidden,
        autocorrect: false,
        enableSuggestions: false,
        keyboardType: numeric ? TextInputType.number : TextInputType.text,
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
        ),
      ),
    );
  }

  Future<void> submit(String action) async {
    if (busy) return;
    if (action == 'unlink') {
      final approved = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text('Unlink ${widget.patient.name}?'),
          content: const Text(
            'Remove this saved sandbox association from Elder Care?',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Unlink'),
            ),
          ],
        ),
      );
      if (!mounted || approved != true) return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final reset = action == 'reset';
      final response = await widget.repository.abhaP1Request(
        widget.patient.id,
        reset: reset,
        action: reset ? null : 'sandbox/$action',
        body: reset
            ? null
            : action == 'unlink'
            ? {'consent': true}
            : {
                'consent': consent,
                'journey': journey,
                'method': method,
                'challenge_id': result['challenge_id'] ?? '',
                if (action == 'start') 'identifier': value('identifier'),
                if (action == 'verify') 'otp': value('otp'),
                if (action == 'verify' && method == 'aadhaar')
                  'mobile': value('mobile'),
                if (action == 'suggest')
                  'details': {for (final key in fields.keys) key: value(key)},
                if (action == 'complete') 'address': selected,
                if (action == 'complete' || passwordLogin)
                  'password': inputs['password']?.text ?? '',
              },
      );
      final next = reset
          ? await widget.repository.abhaP1Request(widget.patient.id)
          : response;
      if (!mounted) return;
      setState(() {
        result = reset || action == 'unlink'
            ? (reset ? (next['sandbox'] as Map<String, dynamic>? ?? {}) : {})
            : {...result, ...response};
        selected = null;
        inputs['otp']?.clear();
        inputs['password']?.clear();
        if (const {'otp', 'choose', 'details', 'enrol'}.contains(stage)) {
          if (action != 'suggest' || challengeTimer == null) {
            challengeTimer?.cancel();
            challengeTimer = Timer(const Duration(minutes: 5), () {
              if (!mounted || stage == 'linked') return;
              setState(() {
                selected = null;
                inputs['password']?.clear();
                inputs['otp']?.clear();
                result = {'stage': 'expired'};
                error = 'Your registration session expired. Start over and request a fresh OTP.';
              });
            });
          }
        } else {
          challengeTimer?.cancel();
          challengeTimer = null;
        }
        if (stage == 'otp') {
          resendAt = DateTime.now().add(const Duration(seconds: 60));
          Future<void>.delayed(const Duration(seconds: 60), () {
            if (mounted) setState(() {});
          });
        }
        if (reset || action == 'unlink' || stage == 'linked') {
          for (final controller in inputs.values) {
            controller.clear();
          }
          consent = false;
          if (!reset && action != 'unlink') result = response;
        }
      });
    } catch (e) {
      if (mounted) setState(() => error = labErrorMessage(e));
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Widget button(String action, String label, {bool enabled = true}) =>
      FilledButton(
        onPressed: busy || !enabled ? null : () => submit(action),
        child: Text(label),
      );

  @override
  Widget build(BuildContext context) {
    final methods = {
      'mobile': 'Mobile number',
      'abha_number': 'ABHA number · ABHA OTP',
      'number_aadhaar': 'ABHA number · Aadhaar OTP',
      'aadhaar': 'Aadhaar',
      if (journey == 'link') 'abha_address': 'ABHA address',
    };
    return Scaffold(
      appBar: AppBar(title: const Text('ABHA sandbox')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Text(
              widget.patient.name,
              style: Theme.of(context).textTheme.headlineSmall,
            ),
            const Text(
              'Use synthetic sandbox identities only. Your saved link stays after the session ends.',
            ),
            const SizedBox(height: 20),
            if (busy) const LinearProgressIndicator(),
            if (stage == 'start') ...[
              SegmentedButton<String>(
                segments: const [
                  ButtonSegment(value: 'link', label: Text('Login & link')),
                  ButtonSegment(value: 'register', label: Text('Register')),
                ],
                selected: {journey},
                onSelectionChanged: busy
                    ? null
                    : (choice) => setState(() {
                        journey = choice.first;
                        method = 'mobile';
                        passwordLogin = false;
                        consent = false;
                        inputs['identifier']?.clear();
                      }),
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                key: ValueKey(journey),
                initialValue: method,
                isExpanded: true,
                items: [
                  for (final entry in methods.entries)
                    DropdownMenuItem(
                      value: entry.key,
                      child: Text(entry.value),
                    ),
                ],
                onChanged: busy
                    ? null
                    : (choice) => setState(() {
                        method = choice!;
                        passwordLogin = false;
                        consent = false;
                        inputs['identifier']?.clear();
                        inputs['password']?.clear();
                      }),
              ),
              const SizedBox(height: 12),
              field(
                'identifier',
                methods[method]!,
                numeric: method != 'abha_address',
              ),
              if (method == 'abha_address')
                SwitchListTile(
                  title: const Text('Use password'),
                  value: passwordLogin,
                  onChanged: busy
                      ? null
                      : (v) => setState(() => passwordLogin = v),
                ),
              if (passwordLogin)
                field('password', 'Sandbox password', hidden: true),
              CheckboxListTile(
                value: consent,
                contentPadding: EdgeInsets.zero,
                title: Text(
                  'I authorize this sandbox request for ${widget.patient.name}.',
                ),
                onChanged: busy
                    ? null
                    : (v) => setState(() => consent = v ?? false),
              ),
              button(
                'start',
                passwordLogin ? 'Sign in' : 'Request OTP',
                enabled: consent,
              ),
            ] else if (stage == 'otp') ...[
              field('otp', 'Sandbox OTP', numeric: true, hidden: true),
              if (method == 'aadhaar' && journey == 'register')
                field('mobile', 'Sandbox mobile', numeric: true),
              button('verify', 'Verify OTP'),
              button(
                'start',
                'Resend OTP after 60 seconds',
                enabled: DateTime.now().isAfter(resendAt!),
              ),
            ] else if (stage == 'details') ...[
              const Text('Complete all fields marked *. Use the LGD state and district codes.'),
              const SizedBox(height: 12),
              for (final entry in fields.entries)
                field(
                  entry.key,
                  const {'lastName', 'monthOfBirth', 'dayOfBirth'}.contains(entry.key)
                      ? entry.value
                      : '${entry.value} *',
                ),
              button('suggest', 'Get address suggestions'),
            ] else if (stage == 'choose' || stage == 'enrol') ...[
              const Text('Choose the address for this parent'),
              for (final address in List<String>.from(result['addresses']))
                ListTile(
                  title: Text(address),
                  selected: selected == address,
                  leading: Icon(
                    selected == address
                        ? Icons.radio_button_checked
                        : Icons.radio_button_unchecked,
                  ),
                  onTap: busy ? null : () => setState(() => selected = address),
                ),
              if (stage == 'enrol') ...[
                TextButton(
                  onPressed: busy ? null : () => setState(() {
                    result = {...result, 'stage': 'details'};
                    selected = null;
                    error = null;
                    inputs['password']?.clear();
                  }),
                  child: const Text('Edit registration details'),
                ),
                const Text(
                  'Use at least 8 characters with uppercase, lowercase, a number and a symbol. '
                  'Avoid spaces and runs of three repeated or consecutive characters or keys.',
                ),
                field('password', 'Create sandbox password', hidden: true),
              ],
              button(
                'complete',
                stage == 'enrol' ? 'Register and link' : 'Confirm link',
                enabled: selected != null,
              ),
            ] else if (stage == 'number_created') ...[
              Text(
                'Sandbox ABHA number created. Use it to register an address.',
              ),
              SelectableText(result['number'].toString()),
            ] else if (stage == 'linked') ...[
              Text('Sandbox linked to ${widget.patient.name}'),
              Text(result['address'].toString()),
              Text(
                result['session_active'] == true
                    ? 'Sandbox session active'
                    : 'Link saved. Sign in again to use ABHA.',
              ),
              if (result['session_active'] != true)
                FilledButton(
                  onPressed: busy
                      ? null
                      : () => setState(() {
                          result = {};
                          journey = 'link';
                          method = 'mobile';
                          passwordLogin = false;
                          consent = false;
                        }),
                  child: const Text('Sign in again'),
                ),
            ],
            if (error != null)
              Text(
                error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            if (stage != 'start')
              TextButton(
                onPressed: busy
                    ? null
                    : () => submit(stage == 'linked' ? 'unlink' : 'reset'),
                child: Text(
                  stage == 'linked' ? 'Unlink sandbox' : 'Start over',
                ),
              ),
          ],
        ),
      ),
    );
  }
}

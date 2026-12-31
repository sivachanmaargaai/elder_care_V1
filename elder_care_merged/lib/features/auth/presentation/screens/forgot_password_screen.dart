import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../../core/constants/app_constants.dart';
import '../../../../core/constants/app_spacing.dart';
import '../../../../core/utils/app_validators.dart';
import '../../../../shared/layouts/auth_layout.dart';
import '../../../../shared/widgets/app_button.dart';
import '../../../../shared/widgets/app_logo.dart';
import '../../../../shared/widgets/app_text_field.dart';
import '../../data/repositories/auth_api_repository.dart';
import '../../domain/repositories/auth_repository.dart';
import '../widgets/auth_header.dart';
import 'otp_verification_screen.dart';

/// Real OTP-verified password reset flow (`POST /auth/reset-password`).
class ForgotPasswordScreen extends StatefulWidget {
  final AuthApiRepository authRepository;
  final String initialMobileNumber;

  const ForgotPasswordScreen({
    super.key,
    required this.authRepository,
    this.initialMobileNumber = '',
  });

  @override
  State<ForgotPasswordScreen> createState() => _ForgotPasswordScreenState();
}

class _ForgotPasswordScreenState extends State<ForgotPasswordScreen> {
  final _phoneFormKey = GlobalKey<FormState>();
  final _passwordFormKey = GlobalKey<FormState>();
  late final TextEditingController _mobileController;
  final _newPasswordController = TextEditingController();
  final _confirmController = TextEditingController();

  bool _otpVerified = false;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _mobileController = TextEditingController(text: widget.initialMobileNumber);
  }

  @override
  void dispose() {
    _mobileController.dispose();
    _newPasswordController.dispose();
    _confirmController.dispose();
    super.dispose();
  }

  Future<void> _sendOtp() async {
    if (_loading || !_phoneFormKey.currentState!.validate()) return;
    final phone = _mobileController.text.trim();
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      await widget.authRepository.requestOtpForPurpose(
        phone,
        purpose: 'password_reset',
      );
      if (!mounted) return;
      await Navigator.of(context).push<void>(
        MaterialPageRoute(
          builder: (_) => OtpVerificationScreen(
            authRepository: widget.authRepository,
            mobileNumber: phone,
            otpPurpose: 'password_reset',
            onContinue: () {
              Navigator.of(context).pop();
              if (mounted) setState(() => _otpVerified = true);
            },
          ),
        ),
      );
    } on AuthException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Unable to send OTP. Please try again.');
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _submitReset() async {
    if (_loading || !_passwordFormKey.currentState!.validate()) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      await widget.authRepository.resetPasswordWithOtp(
        mobileNumber: _mobileController.text.trim(),
        newPassword: _newPasswordController.text,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          const SnackBar(
            content: Text('Password updated successfully. Please sign in.'),
          ),
        );
      Navigator.of(context).pop(true);
    } on AuthException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Unable to reset password. Please try again.');
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;

    return AuthLayout(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const AppLogo(),
          const SizedBox(height: AppSpacing.xxxl),
          AuthHeader(
            title: _otpVerified ? 'Set new password' : 'Reset password',
            subtitle: _otpVerified
                ? 'Choose a strong password (at least 12 characters).'
                : 'Enter your registered mobile number to verify with OTP.',
            showBackButton: true,
          ),
          const SizedBox(height: AppSpacing.xxl),
          if (!_otpVerified)
            Form(
              key: _phoneFormKey,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  AppTextField(
                    label: 'MOBILE NUMBER',
                    hint: 'Enter mobile number',
                    controller: _mobileController,
                    enabled: !_loading,
                    keyboardType: TextInputType.phone,
                    maxLength: AppConstants.mobileNumberLength,
                    inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                    prefixIcon: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: AppSpacing.lg,
                      ),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Text(
                            AppConstants.countryCode,
                            style: theme.textTheme.bodyMedium?.copyWith(
                              color: colors.onSurface,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ),
                    ),
                    validator: AppValidators.mobileNumber,
                    onSubmitted: (_) => _sendOtp(),
                  ),
                  const SizedBox(height: AppSpacing.xl),
                  AppButton(
                    text: 'Send OTP',
                    isLoading: _loading,
                    onPressed: _sendOtp,
                  ),
                ],
              ),
            )
          else
            Form(
              key: _passwordFormKey,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  AppTextField(
                    label: 'NEW PASSWORD',
                    hint: 'Minimum 12 characters',
                    controller: _newPasswordController,
                    enabled: !_loading,
                    isPassword: true,
                    validator: (value) {
                      if (value == null || value.length < 12) {
                        return 'Password must be at least 12 characters.';
                      }
                      return null;
                    },
                  ),
                  const SizedBox(height: AppSpacing.lg),
                  AppTextField(
                    label: 'CONFIRM PASSWORD',
                    hint: 'Re-enter new password',
                    controller: _confirmController,
                    enabled: !_loading,
                    isPassword: true,
                    validator: (value) {
                      if (value != _newPasswordController.text) {
                        return 'Passwords do not match.';
                      }
                      return null;
                    },
                    onSubmitted: (_) => _submitReset(),
                  ),
                  const SizedBox(height: AppSpacing.xl),
                  AppButton(
                    text: 'Update password',
                    isLoading: _loading,
                    onPressed: _submitReset,
                  ),
                ],
              ),
            ),
          if (_error != null) ...[
            const SizedBox(height: AppSpacing.lg),
            Text(
              _error!,
              style: theme.textTheme.bodyMedium?.copyWith(color: colors.error),
            ),
          ],
        ],
      ),
    );
  }
}

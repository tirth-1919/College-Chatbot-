import { apiRequest } from "@/lib/api-client";

export interface CollegeRegistrationPayload {
  college_name: string;
  college_code?: string;
  slug: string;
  official_domain: string;
  official_email: string;
  contact_phone?: string;
  contact_person_name: string;
  contact_person_email: string;
  address?: string;
  city?: string;
  state?: string;
  country?: string;
  description?: string;
  accreditation_details?: string;
  website_url?: string;
  logo_url?: string;
  supporting_documents?: Array<{
    title: string;
    file_url: string;
    document_type: string;
    file_size_bytes?: number;
  }>;
  initial_admin_name?: string;
  initial_admin_email?: string;
  initial_admin_password?: string;
  initial_admin_designation?: string;
}

export interface RegistrationReviewHistory {
  id: string;
  previous_status: string;
  new_status: string;
  comments?: string;
  action_type: string;
  created_at: string;
}

export interface RegistrationDetailData {
  id: string;
  college_id?: string;
  college_name: string;
  college_code?: string;
  slug: string;
  official_domain: string;
  contact_email: string;
  contact_phone?: string;
  contact_person_name: string;
  contact_person_email: string;
  address?: string;
  city?: string;
  state?: string;
  country?: string;
  description?: string;
  accreditation_details?: string;
  website_url?: string;
  logo_url?: string;
  supporting_documents?: CollegeRegistrationPayload["supporting_documents"];
  status: "PENDING" | "UNDER_REVIEW" | "APPROVED" | "REJECTED" | "ADDITIONAL_INFORMATION_REQUIRED";
  tracking_code: string;
  initial_admin_name?: string;
  initial_admin_email?: string;
  reviewed_at?: string;
  review_comments?: string;
  additional_info_requested?: string;
  additional_info_submitted?: string;
  created_at: string;
  updated_at: string;
  review_history?: RegistrationReviewHistory[];
}

export const registrationService = {
  async submitRegistration(payload: CollegeRegistrationPayload): Promise<{
    success: boolean;
    data?: RegistrationDetailData;
    error?: string;
  }> {
    try {
      const res = await apiRequest<RegistrationDetailData>("/college-registrations", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (res.success && res.data) return res;
      return { success: false, error: res.error || "The registration service did not accept the application." };
    } catch (e) {
      return { success: false, error: e instanceof Error ? e.message : "The registration service is unavailable." };
    }
  },

  async getStatus(query: string): Promise<{
    success: boolean;
    data?: RegistrationDetailData;
    error?: string;
  }> {
    try {
      const res = await apiRequest<RegistrationDetailData>(
        `/college-registrations/my-status?query=${encodeURIComponent(query.trim())}`
      );
      if (res.success && res.data) return res;
      return { success: false, error: res.error || "No matching application was found." };
    } catch (e) {
      return { success: false, error: e instanceof Error ? e.message : "Registration status is unavailable." };
    }
  },

  async submitAdditionalInfo(
    trackingCode: string,
    additionalInfo: string,
    additionalDocs: NonNullable<CollegeRegistrationPayload["supporting_documents"]> = []
  ): Promise<{
    success: boolean;
    data?: RegistrationDetailData;
    error?: string;
  }> {
    try {
      const res = await apiRequest<RegistrationDetailData>("/college-registrations/submit-information", {
        method: "POST",
        body: JSON.stringify({
          tracking_code: trackingCode,
          additional_information: additionalInfo,
          additional_documents: additionalDocs,
        }),
      });
      if (res.success && res.data) return res;
      return { success: false, error: res.error || "Additional information could not be submitted." };
    } catch (e) {
      return { success: false, error: e instanceof Error ? e.message : "The registration service is unavailable." };
    }
  },
};


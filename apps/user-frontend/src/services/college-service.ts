import { apiRequest } from "@/lib/api-client";
import { College } from "@/types/college";

export type AdmissionDeadline = {
  id: string;
  name: string;
  deadline_date: string;
  course_name: string;
  source_document?: string | null;
  source_page?: number | null;
};

export const collegeService = {
  async getColleges(onlyApproved: boolean = true) {
    return apiRequest<College[]>(`/colleges${onlyApproved ? "" : "?all_colleges=true"}`);
  },

  async getCollegeByIdOrSlug(idOrSlug: string) {
    return apiRequest<College>(`/colleges/${idOrSlug}`);
  },

  async getAdmissionDeadlines(collegeId: string) {
    return apiRequest<AdmissionDeadline[]>(
      `/colleges/${encodeURIComponent(collegeId)}/admission-deadlines`
    );
  },
};

